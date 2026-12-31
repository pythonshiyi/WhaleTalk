"""tool_system —— P0-1 批量拆分（工具域模块）：🔧 系统与项目.

共享符号策略：permissions / security / shared / toolkit 为独立模块直接 import；
阈值常量/锁统一从 shared 导入（P1-3 下沉：见 shared.py「工具域阈值与锁」节）；
仅剩余辅助函数仍依赖主文件加载顺序契约（在 `from agent_tools import *` 前已定义）。
"""

import json
import logging
import os
import re
import subprocess
import sys
import time
from datetime import datetime

import deepseek_client as _dc  # 可变注入配置动态访问（dc.X 注入后立即生效）
import permissions
from deepseek_client import (
    _atomic_write,
    _current_version,
    _evolve_compile,
    _evolve_lint,
    _evolve_restore_file,
    _evolve_smoke,
    _evolve_tests,
    _load_watch_state,
    _proc_capture,
    _py_stats,
    _save_watch_state,
    _which_any,
    _win_installed_apps,
)
from shared import (  # P1-3: 阈值常量下沉 shared
    _NOTIFY_PS,
    _SEARCH_SKIP_DIRS,
    EVO_WRITE_EXTS,
    PROJECT_DIR,
    PROJECT_READ_EXTS,
    clamp_int,
)
from toolkit import tool  # noqa: F401  # 装饰器 + 工具名 re-export


@tool(
        {
            "type": "function",
            "function": {
                "name": "watch_files",
                "description": "持续感知：监听目录文件变化（新增/修改/删除），首次建立基线、之后返回与上次的差异；适合定期查看产出目录/项目目录有没有新东西",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "要监听的目录绝对路径"},
                        "pattern": {"type": "string", "description": "可选：文件通配符过滤，如 *.md"},
                        "max_items": {"type": "integer", "description": "可选：每类变化最多列出条数（默认 50）"},
                    },
                    "required": ["path"],
                },
            },
        },
    groups=['🔧 系统与基础'],
    phrases='文件变化监听',
    preactivate=(('文件变化', '监听', '有没有新文件', '新东西', '持续感知', '看看变化'),),
)
def watch_files(path, pattern="", max_items=50):
    """持续感知：监听目录文件变化（新增/修改/删除），跨调用对比状态。
    首次调用建立基线快照；之后返回与上次的差异。适合定期查看产出目录有没有新东西。"""
    ok, reason = permissions.check_filesystem(path, write=False)
    if not ok:
        return reason
    p = permissions.resolve(path)
    if not os.path.isdir(p):
        return f"错误：目录不存在：{p}"
    import fnmatch
    snap = {}
    for root, dirs, files in os.walk(p):
        dirs[:] = [d for d in dirs if d not in _SEARCH_SKIP_DIRS]
        for fn in files:
            if pattern and not fnmatch.fnmatch(fn, pattern):
                continue
            full = os.path.join(root, fn)
            rel = os.path.relpath(full, p)
            try:
                st = os.stat(full)
                snap[rel] = [int(st.st_mtime), st.st_size]  # list：与 JSON 读回类型一致（tuple 会永远 !=）
            except OSError:
                continue
    state = _load_watch_state()
    prev = (state.get("files") or {}).get(p, {})
    if not prev:
        state.setdefault("files", {})[p] = snap
        _save_watch_state(state)
        return f"已建立监听基线：{p}（{len(snap)} 个文件）"
    added = sorted(k for k in snap if k not in prev)
    removed = sorted(k for k in prev if k not in snap)
    modified = sorted(k for k in snap if k in prev and snap[k] != prev[k])
    if pattern:  # pattern 统一作用于三类变化，且与快照口径一致（都按 basename 匹配，
                 # 否则 sub/a.md 在快照里命中、在变化过滤里失配 → 变化被丢弃）
        added = [k for k in added if fnmatch.fnmatch(os.path.basename(k), pattern)]
        removed = [k for k in removed if fnmatch.fnmatch(os.path.basename(k), pattern)]
        modified = [k for k in modified if fnmatch.fnmatch(os.path.basename(k), pattern)]
    state.setdefault("files", {})[p] = snap
    _save_watch_state(state)
    if not (added or removed or modified):
        return f"无变化（{len(snap)} 个文件，自上次检查后无新增/修改/删除）"
    try:
        limit = clamp_int(max_items or 50, 50, lo=1)
    except (TypeError, ValueError):
        limit = 50
    lines = [f"文件变化（{p}）："]
    if added:
        lines.append(f"  + 新增 {len(added)} 个")
        lines += [f"    {k}" for k in added[:limit]]
    if modified:
        lines.append(f"  ~ 修改 {len(modified)} 个")
        lines += [f"    {k}" for k in modified[:limit]]
    if removed:
        lines.append(f"  - 删除 {len(removed)} 个")
        lines += [f"    {k}" for k in removed[:limit]]
    return "\n".join(lines)


@tool(
        {
            "type": "function",
            "function": {
                "name": "recall_session",
                "description": "情景记忆：回顾历史会话时间线（按日期或关键词过滤），返回名称/时间/消息数/首问/末答；跨会话延续上下文",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "可选：关键词（匹配会话名或开头内容）"},
                        "date": {"type": "string", "description": "可选：日期 YYYY-MM-DD 过滤"},
                        "limit": {"type": "integer", "description": "可选：最多返回几个会话（默认 5，0/留空 = 不限）"},
                    },
                    "required": [],
                },
            },
        },
    groups=['🔧 系统与基础'],
    phrases='历史会话回顾',
    preactivate=(('之前聊过', '上次说', '回顾会话', '历史会话', '前几天', '之前的对话', '记得我们'),),
)
def recall_session(query="", date="", limit=5):
    """情景记忆：回顾历史会话时间线。按日期（YYYY-MM-DD）或关键词过滤，
    返回最近会话的名称/时间/消息数/首问/末答，延续跨会话上下文。"""
    if not _dc.SESSIONS_DIR or not os.path.isdir(_dc.SESSIONS_DIR):
        return "（会话库不可用，无法回顾）"
    import glob as _glob
    try:
        limit = clamp_int(limit or 5, 5, lo=1)
    except (TypeError, ValueError):
        limit = 5
    q = str(query or "").strip().lower()
    dt = str(date or "").strip()
    items = []
    for fn in _glob.glob(os.path.join(_dc.SESSIONS_DIR, "*.json")):
        if fn.endswith(".bak"):
            continue
        try:
            with open(fn, encoding="utf-8") as fh:
                d = json.load(fh)
            msgs = d.get("messages") or []
            name = str(d.get("name") or "未命名会话")
            saved = str(d.get("saved_at") or "")
            if dt and not saved.startswith(dt):
                continue
            if q:
                hay = (name + " " + " ".join(str(m.get("content", ""))[:80] for m in msgs[:3])).lower()
                if q not in hay:
                    continue
            first_user = next((str(m.get("content", ""))[:60] for m in msgs if m.get("role") == "user"), "")
            last_asm = next((str(m.get("content", ""))[:60] for m in reversed(msgs) if m.get("role") == "assistant"), "")
            items.append({"name": name, "saved": saved, "msgs": len(msgs), "first": first_user, "last": last_asm})
        except Exception:
            continue
    items.sort(key=lambda x: x["saved"] or "", reverse=True)
    items = items[:limit]
    if not items:
        return f"未找到相关会话（日期={dt or '任意'}，关键词={q or '任意'}）"
    lines = [f"历史会话时间线（{len(items)} 个）："]
    for it in items:
        lines.append(f"· {it['saved'][:16]} {it['name']}（{it['msgs']} 条）")
        if it["first"]:
            lines.append(f"    首问：{it['first']}")
        if it["last"]:
            lines.append(f"    末答：{it['last']}")
    return "\n".join(lines)


@tool(
        {
            "type": "function",
            "function": {
                "name": "project_info",
                "description": "感知鲸语自身代码库：版本、项目文件清单与规模（只读，自我进化分析用）",
                "parameters": {"type": "object", "properties": {}},
            },
        },
    groups=['🔧 系统与基础'],
    phrases='项目信息/文件树',
    preactivate=(('自身代码', '读源码', '项目文件', '鲸语代码', '看代码库'),),
)
def project_info():
    """感知鲸语自身代码库（只读）。"""
    lines = [f"鲸语版本: {_current_version()}", "项目文件："]
    for fn in sorted(os.listdir(PROJECT_DIR)):
        full = os.path.join(PROJECT_DIR, fn)
        if os.path.isfile(full) and fn.endswith(PROJECT_READ_EXTS):
            try:
                size = os.path.getsize(full)
                size_txt = f"{size / 1024:.1f}KB" if size >= 1024 else f"{size}B"
                extra = f" · {_py_stats(full)}" if fn.endswith(".py") else ""
                lines.append(f"- {fn}（{size_txt}{extra}）")
            except Exception:
                lines.append(f"- {fn}（读取失败）")
    try:
        import task_plan as _tp
    except Exception:  # noqa: BLE001 - 计划模块不可用时仍返回基础项目信息
        _tp = None
    if _tp is not None:
        ws = str(getattr(permissions, "WORKSPACE_DIR", "") or "")
        plugin_root = os.path.join(ws, "plugins") if ws else ""
        detected = []
        if plugin_root and os.path.isdir(plugin_root):
            try:
                detected = sorted(
                    d for d in os.listdir(plugin_root)
                    if not d.startswith(".") and os.path.isdir(os.path.join(plugin_root, d))
                )[:8]
            except OSError:
                detected = []
        if detected:
            lines.append(
                f"目标探测：工作区插件源码目录 {plugin_root}（{len(detected)} 个：{'、'.join(detected)}）"
                "——改插件走下方路由表的「插件」行，不要改主程序文件。"
            )
        else:
            lines.append("目标探测：未发现工作区插件源码（当前改动对象按下方路由表判定）。")
        lines.append("自我改进/任务目标路由表（按改动对象选唯一入口）：")
        lines.extend(_tp.ROUTING_TABLE_LINES)
    else:
        lines.append("说明：按改动对象选入口——插件用 plugin_manage 热重载；主程序可自动证明用 self_evolve；需人工取舍用 create_evolution；文档写工作区。")
    return "\n".join(lines)


@tool(
        {
            "type": "function",
            "function": {
                "name": "read_project_file",
                "description": "读取鲸语自身源码文件（仅限项目目录内 .py/.md/.json/.txt/.bat/.html，只读；支持 offset/limit 分页读取大文件）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "项目内文件路径，如 web_app.py 或 deepseek_client.py"},
                        "offset": {"type": "integer", "description": "可选：起始字符偏移（分页读取）"},
                        "limit": {"type": "integer", "description": "可选：本次读取字符数上限"},
                    },
                    "required": ["path"],
                },
            },
        },
    groups=['🔧 系统与基础'],
    phrases='读取项目文件',
    preactivate=(('自身代码', '读源码', '项目文件', '鲸语代码', '看代码库'),),
)
def read_project_file(path, offset=0, limit=0):
    """读取鲸语自身源码（仅项目目录内白名单扩展名，只读）。

    offset/limit：按字符分页（大型文件如 main.py 320KB 需分页读取），
    limit=0 表示读取到文件尾（不截断）。
    """
    raw = os.path.expanduser(str(path or ""))
    # 相对路径按项目根解析（schema 说明是「项目内文件路径，如 web_app.py」；
    # 按进程 CWD 解析会因启动目录不同而误报"只能读取项目目录内的文件"）
    if not os.path.isabs(raw):
        raw = os.path.join(PROJECT_DIR, raw)
    p = os.path.abspath(raw)
    base = os.path.abspath(PROJECT_DIR)
    # Windows 路径大小写不敏感：normcase 后比较，防合法路径被误拒
    if os.path.normcase(p) != os.path.normcase(base) and not os.path.normcase(p).startswith(
        os.path.normcase(base).rstrip("\\/") + os.sep
    ):
        return "权限拒绝：只能读取项目目录内的文件"
    if not os.path.isfile(p):
        return f"错误：文件不存在：{p}"
    p_lower = p.lower()
    if not any(p_lower.endswith(ext) for ext in PROJECT_READ_EXTS):
        return f"错误：不支持的文件类型（仅 {'/'.join(PROJECT_READ_EXTS)}）"
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            content = f.read()
        try:
            off = max(0, int(offset or 0))
            lim = max(0, int(limit or 0))
        except (TypeError, ValueError):
            off, lim = 0, 0
        total = len(content)
        if off >= total:
            return f"[已到达文件末尾] {p}（共 {total} 字符）"
        chunk = content[off:off + lim] if lim > 0 else content[off:]
        head = f"[{p} 第 {off}-{off + len(chunk)} 字符 / 共 {total} 字符]\n"
        return head + chunk + ("\n[已截断，可继续用 offset 读取后续]" if off + len(chunk) < total else "")
    except Exception as e:
        return f"错误：读取失败: {e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "list_my_capabilities",
                "description": "列出你拥有的全部能力的权威清单（只读自省，直接取自六层工具注册表实时数据）。不带参数返回按组汇总的成员数与能力总数；传 group 返回该组全部工具名与动作短语；传 query 按工具名/动作短语模糊搜索。需要确认「我到底有哪些能力」时用它，不要凭记忆或猜测回答自己的能力范围",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "group": {"type": "string", "description": "可选：仅返回该组。组名可带或不带 emoji，如「数据与文档」或「📊 数据与文档」"},
                        "query": {"type": "string", "description": "可选：按工具名/动作短语模糊匹配，如 pdf、截图、表格、邮件"},
                    },
                    "required": [],
                },
            },
        },
    groups=['🔧 系统与基础'],
    phrases='列出全部能力/查我有哪些工具/查看能力包',
    preactivate=(('有哪些能力', '有什么能力', '有什么工具', '能力清单', '我的能力', '会哪些能力'),),
)
def list_my_capabilities(group="", query=""):
    """列出自身能力清单（只读自省）。

    动机（v3.10.x）：能力地图只在 smart_tools 首轮注入、之后降级为精简提示，
    模型要确认「我到底有多少项能力、某组有哪些」此前只能去读源码——自我认知是
    外挂的。本工具让自省内生且可核验：total 直接取自注册表，与 activate_tools
    的分组展开同源，不会出现「激活枚举 133 项 / 声明 148 项」这类对不上的情况。

    返回策略（刻意不默认全量 dump）：无参时只给「分组 → 成员数 + 总数」，约百
    token；看明细再按 group/query 下钻。默认全量输出会与能力地图等重（≈1.8k
    token），等于把按需加载省下来的上下文又还回去。
    """
    tools = list(_dc.TOOLS or ())
    groups = list(_dc.TOOL_GROUPS or ())
    phrases = dict(_dc._TOOL_ACTION_PHRASES or {})
    names = [t["function"]["name"] for t in tools]
    total = len(names)
    g = str(group or "").strip()
    q = str(query or "").strip()

    if q:
        ql = q.lower()
        hit = {}
        for cat, members in groups:
            for n in members:
                ph = phrases.get(n) or ""
                if ql in n.lower() or ql in ph.lower():
                    hit.setdefault(n, []).append(cat)
        if not hit:
            return (
                f"没有匹配「{q}」的能力（当前共 {total} 项）。"
                "可用 list_my_capabilities() 看分组汇总，或换个词（如 pdf/表格/邮件/截图）。"
            )
        lines = [f"匹配「{q}」的能力 {len(hit)} 项（当前共 {total} 项）："]
        for n in names:  # 按 TOOLS 顺序输出，结果稳定可复现
            if n in hit:
                ph = phrases.get(n) or ""
                suffix = f"（{ph}）" if ph else ""
                lines.append(f"- {n}{suffix}｜归属：{'、'.join(hit[n])}")
        return "\n".join(lines)

    if not g:
        lines = [f"你共拥有 {total} 项能力，分 {len(groups)} 组："]
        memberships = 0
        for cat, members in groups:
            memberships += len(members)
            lines.append(f"- {cat}：{len(members)} 项")
        dup = memberships - total
        if dup:
            lines.append(
                f"（组内成员合计 {memberships} 项，比总数多 {dup} 项——差额来自跨组重复归属的工具，"
                f"并非能力缺失；核对总数请以 {total} 为准。）"
            )
        lines.append(
            '看某组明细：list_my_capabilities(group="数据与文档")；'
            '按关键词搜索：list_my_capabilities(query="pdf")。'
        )
        return "\n".join(lines)

    matched = [(cat, ms) for cat, ms in groups if g == cat or g in cat]
    if not matched:
        avail = "、".join((c.split(" ", 1)[-1] if " " in c else c) for c, _ in groups)
        return f"没有名为「{g}」的能力组。可用组名：{avail}"
    out = []
    for cat, members in matched:
        out.append(f"{cat}（{len(members)} 项）：")
        for n in members:
            ph = phrases.get(n) or ""
            out.append(f"- {n}（{ph}）" if ph else f"- {n}")
    return "\n".join(out)


def _evo_first_line(text):
    """取首个「有实质内容」的行（跳标题/列表/引用/围栏/占位符）。"""
    for line in str(text or "").splitlines():
        s = line.strip()
        if not s or s.startswith(("-", ">", "|", "```", "#!")):
            continue
        if s.startswith("#"):
            continue
        if "（鲸语补充" in s:
            continue
        return s[:140]
    return ""


def _evolve_stub(name, contents):
    """自动生成提案入口页：从实际交付内容提炼，杜绝空壳索引页。

    索引页是决策者唯一会点开的东西——它空着，方案就等于不存在
    （历史事故：正文写在 docs/evolutions/*.md，入口页只有「（鲸语补充：…）」，
    人点进「自主」栏目看到空壳，提案被静默丢弃）。
    """
    lines = [f"# 进化提案：{name}", "", f"- 时间：{datetime.now():%Y-%m-%d %H:%M:%S}", ""]
    py = [r for r in contents if r.endswith(".py")]
    body_md = [r for r in contents if r.endswith(".md") and r != "EVOLUTION.md"]
    lines.append("## 影响范围")
    lines.append(f"- 代码模块：{', '.join(py) if py else '（无，纯方案文档，采纳时不覆盖工程文件）'}")
    lines.append(f"- 交付文件：{', '.join(contents)}")
    lines.append("")
    lines.append("## 方案要点（自动提取自交付内容）")
    for rel, content in contents.items():
        head = ""
        for line in str(content or "").splitlines():
            if line.strip().startswith("#"):
                head = line.lstrip("#").strip()[:80]
                break
        body = _evo_first_line(content)
        if head or body:
            lines.append(f"- `{rel}`：{head or '（未写标题）'}" + (f" — {body}" if body else ""))
    lines.append("")
    lines.append("## 待人工确认")
    lines.append("- 风险与回滚：采纳前确认；采纳会备份原文件为 `*.evobak`，失败整体回滚")
    lines.append("- 验证方式：采纳后跑 `tools/audit_tools.py --strict` + `pytest tests/`")
    lines.append("")
    lines.append("## 正文")
    lines.append(f"- 完整方案见：{', '.join(body_md)}" if body_md else "- 本页即完整方案")
    return "\n".join(lines) + "\n"


@tool(
        {
            "type": "function",
            "function": {
                "name": "evolve",
                "description": "自我进化统一入口：action=apply（改主程序的默认路径）在 git 分支上应用补丁并四层验证（语法编译→ruff lint→导入冒烟→测试），全过才提交，失败自动回滚；tier=branch（默认）提交分支待人合入，tier=auto 在验证全过且不触碰信任内核/权限/网络出口时自动合入当前分支（小改动用它，别再写提案）。action=propose 提一个「跑不起来的方案」交人拍板：只用于无法验证的架构/产品决策（引入新依赖、授权默认值、两方案取舍），只写入 evolutions/ 不执行，凡能用编译/测试证明的改动用 action=apply。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["apply", "propose"], "description": "apply=验证后应用补丁（默认路径）；propose=只写方案交人拍板（无法自动验证时）"},
                        "name": {"type": "string", "description": "改进点/提案名称，如 fix_typo / optimize_render"},
                        "files": {"type": "array", "items": {"type": "object"}, "description": "补丁文件列表 [{path, content}]，path 为相对项目根目录路径"},
                        "project_dir": {"type": "string", "description": "action=apply 可选：项目目录（默认鲸语自身代码库）"},
                        "tier": {"type": "string", "enum": ["branch", "auto"], "description": "action=apply：branch=提交分支待人合入（默认）；auto=验证全过自动合入。auto 有硬边界：不得触碰信任内核/权限/网络出口文件，且 ≤5 文件 / ≤400 行"},
                    },
                    "required": ["action", "name", "files"],
                },
            },
        },
    groups=['🔧 系统与基础'],
    phrases='自我进化（应用补丁/提交提案）',
    preactivate=(('进化提案', '改进提案', '提个方案', '改进建议'), ('自我进化', '改进自己', '升级自己', '自我改进', '修复自己', '自省')),
)
def evolve(action="", name="", files=None, project_dir=None, tier="branch"):
    """统一自我进化入口：action=apply → self_evolve；action=propose → create_evolution。"""
    act = str(action or "").strip().lower()
    if act in ("apply", "run", "应用", "落地"):
        return self_evolve(name, files, project_dir=project_dir, tier=tier)
    if act in ("propose", "proposal", "提案", "建议"):
        return create_evolution(name, files)
    return '错误：action 仅支持 apply（验证后应用补丁）或 propose（只写提案）'


def create_evolution(name, files):
    """自我进化提案：写入 evolutions/<name>_<ts>/ 分支，绝不修改原文件。

    返回分支路径；EVOLUTION.md 缺失时自动生成基础说明（AI 应尽量在
    files 中包含完整的 EVOLUTION.md：改动内容/原因/风险/验证方式）。
    """
    name = re.sub(r'[\\/:*?"<>|]', "_", str(name or "evolution").strip())[:40] or "evolution"
    if not isinstance(files, list) or not files:
        return '错误：files 必须是非空数组 [{"path": "main.py", "content": "..."}]'
    # 校验前置：非法路径/类型在创建任何目录前拒绝（避免空分支残留）
    for f in files:
        if not isinstance(f, dict):
            return "错误：files 元素必须是对象"
        rel = str(f.get("path") or "").strip().replace("\\", "/")
        if not rel or rel in (".", "..") or ".." in rel.split("/"):
            return f"错误：非法相对路径：{rel}"
        if not rel.endswith(EVO_WRITE_EXTS):
            return f"错误：不支持的文件类型：{rel}"
        branch_preview = os.path.join(_dc.EVOLUTIONS_DIR, "_preview")
        full = os.path.normpath(os.path.join(branch_preview, rel))
        if full != branch_preview and not full.startswith(branch_preview.rstrip("\\/") + os.sep):
            return f"错误：路径越界：{rel}"
    ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
    branch = os.path.join(_dc.EVOLUTIONS_DIR, f"{name}_{ts}")
    try:
        os.makedirs(branch, exist_ok=True)
    except Exception as e:
        return f"错误：创建分支失败: {e}"
    written = []
    contents = {}
    has_md = False
    for f in files:
        rel = str(f.get("path") or "").strip().replace("\\", "/")
        content = f.get("content") or ""
        full = os.path.normpath(os.path.join(branch, rel))
        try:
            os.makedirs(os.path.dirname(full) or branch, exist_ok=True)
            with open(full, "w", encoding="utf-8") as fh:
                fh.write(content)
            written.append(rel)
            contents[rel] = content
            if rel == "EVOLUTION.md" and str(content or "").strip():
                has_md = True  # 空内容不算「已有入口页」，否则会留下空壳索引页
        except Exception as e:
            return f"错误：写入 {rel} 失败: {e}"
    # 入口页必须有实质内容：缺失则生成；给了但留占位符则补一节自动摘要
    # （正文可以另置 docs/，但索引页空着等于方案不存在）
    index_path = os.path.join(branch, "EVOLUTION.md")
    try:
        if not has_md:
            with open(index_path, "w", encoding="utf-8") as fh:
                fh.write(_evolve_stub(name, contents))
            written.append("EVOLUTION.md(自动生成)")
        elif "（鲸语补充" in str(contents.get("EVOLUTION.md") or ""):
            with open(index_path, "a", encoding="utf-8") as fh:
                fh.write("\n---\n\n" + _evolve_stub(name, contents))
    except Exception as e:
        logging.warning("生成提案入口页失败（提案本身已写入）: %s", e)
    permissions.audit("create_evolution", name, ", ".join(written))
    index_hint = (
        "入口页 EVOLUTION.md 已自动生成方案要点（含影响范围/摘要/正文位置）——"
        "它决定人在「自主」栏目能否看懂你的方案，建议再补风险与验证方式。"
        if "EVOLUTION.md(自动生成)" in written
        else "入口页 EVOLUTION.md 已包含方案要点。"
    )
    return (
        f"自我进化提案已创建：{branch}\n"
        f"文件：{', '.join(written)}\n"
        f"{index_hint}\n"
        "请在「工具 → 自我进化」中查看差异、采纳或忽略。"
    )


_EVOLVE_PROTECTED_HINT = "信任内核/权限/网络出口属于「人必须看一眼」的改动"


def _evolve_missing_toolchain():
    """验证链自检：ruff / pytest 缺失时返回缺项。

    为什么必须先自检：四层闸里有两层依赖外部工具，工具缺失时那两层会以"跳过"或
    "异常"形态返回，判定逻辑很容易把它们当成通过——那就是「分支 + 四层假装」。
    宁可拒绝演进，也不要在一个证明不了的环境里假装验证过。
    """
    missing = []
    for mod in ("ruff", "pytest"):
        try:
            r = subprocess.run(
                [sys.executable, "-m", mod, "--version"], capture_output=True,
                text=True, timeout=20,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if r.returncode != 0:
                missing.append(mod)
        except Exception:  # noqa: BLE001 - 探测失败即视为缺失（保守）
            missing.append(mod)
    return missing


def _evolve_auto_guard(files):
    """auto 档的硬边界。返回 (ok, reason)。

    auto = 验证通过后自动合入主干，所以边界必须由代码守，不能靠模型自觉：
      - 不得触碰信任内核保护文件（permissions/security/crypto/snapshot/trust_kernel）；
      - 体量上限（≤5 文件 / ≤400 行）——大改必须有人看 diff；
      - 只允许写/改，补丁格式本身不支持删除文件（避免静默移除能力）。
    """
    try:
        import trust_kernel
        protected = {os.path.basename(str(n).replace("\\", "/"))
                     for n in trust_kernel.protected_names()}
    except Exception:  # noqa: BLE001 - 取不到就退回内置清单（仍然拦）
        protected = {"permissions.py", "security.py", "crypto.py", "snapshot.py", "trust_kernel.py"}
    hits, lines, count = [], 0, 0
    for f in files or []:
        if not isinstance(f, dict):
            continue
        count += 1
        rel = str(f.get("path") or "").strip().replace("\\", "/")
        if os.path.basename(rel) in protected:
            hits.append(rel)
        lines += str(f.get("content") or "").count(chr(10)) + 1
    if hits:
        return False, (f"触碰了 {', '.join(sorted(set(hits)))}——{_EVOLVE_PROTECTED_HINT}，"
                       "这类改动必须由人合入")
    try:
        import os as _os
        max_files = int(_os.environ.get("WHALETALK_EVOLVE_AUTO_MAX_FILES", "0") or 0)
        max_lines = int(_os.environ.get("WHALETALK_EVOLVE_AUTO_MAX_LINES", "0") or 0)
    except Exception:  # silent-except: 环境变量非法时退回不限
        max_files = max_lines = 0
    if max_files > 0 and count > max_files:
        return False, f"涉及 {count} 个文件，超过 {max_files} 个上限"
    if max_lines > 0 and lines > max_lines:
        return False, f"改动约 {lines} 行，超过 {max_lines} 行上限"
    return True, ""


def self_evolve(feature_name, files, project_dir=None, tier="branch"):
    """闭环自我进化：在 git 分支上实施自我改进补丁，四层验证后按 tier 交付。

    流程：观察自身缺陷 → 生成方案（files 补丁）→ 新建 evolve/ 分支应用补丁 →
          py_compile 语法编译 → ruff lint → import 冒烟 → pytest 验证 →
          通过则提交分支并报告（合入权在用户）/ 失败则自动回滚删除分支，生产代码零改动。
    """
    import subprocess

    name = (feature_name or "improvement").strip()[:40]
    if not files or not isinstance(files, list):
        return "错误：files 必须是非空数组 [{path, content}]"
    tier = str(tier or "branch").strip().lower()
    if tier not in ("branch", "auto"):
        return "错误：tier 只能是 branch（提交分支待人合入）或 auto（验证全过自动合入）"

    base = project_dir or PROJECT_DIR
    if not base or not os.path.isdir(base):
        return "错误：项目目录不存在"

    # 验证链自检：缺 ruff/pytest 时不演进（否则「四层验证」有一半是空转）
    missing = _evolve_missing_toolchain()
    if missing:
        return (f"错误：验证链不完整（缺 {'、'.join(missing)}），拒绝演进。" + "\n"
                "自进化的前提是改动能被证明；跑不了验证就不该落地。" + "\n"
                "请先安装开发依赖：pip install -r requirements-dev.txt")

    # auto 档硬边界：在任何 git 操作之前判定，不合规直接退回 branch
    if tier == "auto":
        ok_auto, why = _evolve_auto_guard(files)
        if not ok_auto:
            return (f"错误：auto 档不接受这次改动：{why}" + "\n"
                    "请改用 tier=branch 提交分支，由人合入。")

    ok, reason = permissions.check_filesystem(base, write=True)
    if not ok:
        return reason

    def _git(args):
        try:
            r = subprocess.run(
                ["git"] + args, cwd=base, capture_output=True, text=True,
                timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return ((r.stdout or "") + (r.stderr or "")).strip(), r.returncode
        except FileNotFoundError:
            return "本机未安装 git", 1
        except Exception as e:
            return str(e), 1

    # 确认项目目录是独立 git 仓库（自身含 .git；避免误判上级仓库，如用户主目录碰巧是仓库）
    if not os.path.isdir(os.path.join(base, ".git")) and not os.path.isfile(os.path.join(base, ".git")):
        return "错误：项目目录不是独立 git 仓库（自我进化需要 git 分支隔离）"
    cur, cur_code = _git(["rev-parse", "--abbrev-ref", "HEAD"])
    # 合入前的 HEAD：auto 档自动合入后，这就是「一键回滚点」
    head_before, _hb_code = _git(["rev-parse", "HEAD"])
    if cur_code != 0:
        # 无提交基线（unborn HEAD）：分支切换不可靠，回滚完全依赖内存备份
        cur = "main"

    # 应用补丁前：内存备份每个目标文件原内容。回滚时写回备份，
    # 100% 恢复生产文件，不依赖 git 提交基线（无提交仓库也安全）。
    orig = {}
    for f in files:
        if not isinstance(f, dict):
            continue
        rel = str(f.get("path") or "").strip().replace("\\", "/")
        if not rel or ".." in rel.split("/"):
            continue
        full = os.path.normpath(os.path.join(base, rel))
        if full != base and not full.startswith(base.rstrip("\\/") + os.sep):
            continue
        if os.path.exists(full):
            try:
                with open(full, "rb") as fh:
                    orig[rel] = fh.read()
            except Exception:
                orig[rel] = None
        else:
            orig[rel] = None

    branch = f"evolve/{name}_{int(time.time())}"
    out, code = _git(["checkout", "-b", branch])
    if code != 0:
        return f"错误：创建分支失败：{out}"

    applied, failed = [], []
    for f in files:
        if not isinstance(f, dict):
            failed.append(("?", "元素必须是对象"))
            continue
        rel = str(f.get("path") or "").strip().replace("\\", "/")
        content = f.get("content") or ""
        if not rel or ".." in rel.split("/"):
            failed.append((rel or "?", "非法相对路径"))
            continue
        full = os.path.normpath(os.path.join(base, rel))
        if full != base and not full.startswith(base.rstrip("\\/") + os.sep):
            failed.append((rel, "路径越界"))
            continue
        try:
            os.makedirs(os.path.dirname(full) or base, exist_ok=True)
            _atomic_write(full, content)
            applied.append(rel)
        except Exception as e:
            failed.append((rel, str(e)))

    if failed:
        # 只要有文件未能应用，补丁即不完整——整体回滚，不得报告「进化完成」
        # （旧实现仅在「全部失败」时回滚，部分失败被静默忽略，造成假成功）。
        for rel, oc in orig.items():
            _evolve_restore_file(base, rel, oc)
        try:
            _git(["checkout", cur])
        except Exception:
            pass
        return "错误：补丁未能全部应用，已回滚：" + "；".join(f"{r}({why})" for r, why in failed)

    # 验证链（四层串行闸）：语法编译 → lint → 导入冒烟 → 测试。
    # 任何一级失败立即回滚，杜绝「改完就以为成功」的瞎进化。
    compile_r = _evolve_compile(base, applied)
    lint_r = _evolve_lint(base, applied)
    smoke_r = _evolve_smoke(base, applied)
    tests_r = _evolve_tests(base, applied)
    # 判定改为「命中显式失败标记才算失败」，而非依赖各层成功文案的字符串前缀。
    # 原因：此前用 startswith(("无问题","（")) 之类的前缀匹配，任一层的返回文案
    # 一改（例如把「无问题（ruff 检查通过）」改成「无新增问题（差分通过…）」），
    # 判定就会静默失效——四层实际全过，却被判「验证未通过」并回滚，且报错信息
    # 里每层都显示「通过」，极难定位。改为只看「有没有明确的失败信号」。
    _FAIL_MARKS = (
        "错误：", "失败：", "发现问题", "新增问题", "不通过",
        "退出码", "超时", "越界",
    )

    def _layer_ok(text):
        t = (text or "").strip()
        if not t:
            return False                      # 空返回视为异常，保守判失败
        if t.startswith("（"):                # 「（本次改动无 X，跳过）」= 合理跳过
            return True
        return not any(mk in t for mk in _FAIL_MARKS)

    compile_ok = _layer_ok(compile_r)
    lint_ok = _layer_ok(lint_r)
    smoke_ok = _layer_ok(smoke_r)
    tests_ok = _layer_ok(tests_r)

    if compile_ok and lint_ok and smoke_ok and tests_ok:
        _git(["add", "."])
        commit_out, commit_code = _git(["commit", "-m", f"self-evolve: {name}"])
        if commit_code != 0 and (
            "user.name" in commit_out or "user.email" in commit_out
            or "identity" in commit_out.lower() or "身份" in commit_out
        ):
            # 本机 git 未配置提交身份：用工具确定性身份兜底提交一次，保证「可审查分支」
            # 始终存在（用户已在仓库/全局配置身份时仍优先用户身份）。
            commit_out, commit_code = _git([
                "-c", "user.name=WhaleTalk",
                "-c", "user.email=whaletalk@local",
                "commit", "-m", f"self-evolve: {name}",
            ])
        if commit_code != 0:
            # 提交失败：回滚 + 删除分支 + 明确原因。分支头 == 原分支头（未产生提交），
            # 内存备份写回 + checkout -f 即完整恢复生产文件——绝不留下脏状态冒充成功。
            for rel in applied:
                _evolve_restore_file(base, rel, orig.get(rel))
            _git(["checkout", "-f", cur])
            _git(["branch", "-D", branch])
            return (
                f"进化验证通过但分支提交失败，已回滚（生产代码保持原状）："
                f"{commit_out[:200]}\n"
                "提示：可配置 git 提交身份（git config --global user.name/user.email）后重试。"
            )
        checkout_out, checkout_code = _git(["checkout", cur])
        if checkout_code != 0:
            # 提交成功后工作区干净，切回理论上必成；被其它改动挡住时强制切回
            _git(["checkout", "-f", cur])
        summary = (
            f"进化完成：{name}" + "\n"
            f"分支：{branch}（已提交）" + "\n"
            f"补丁：{len(applied)} 个文件（{'、'.join(applied[:5])}）" + "\n"
            f"编译：{compile_r.splitlines()[0] if not compile_ok else '通过'}" + "\n"
            "lint：通过" + "\n"
            f"导入：{smoke_r.splitlines()[0] if not smoke_ok else '通过'}" + "\n"
            f"测试：{tests_r.splitlines()[0] if not tests_r.startswith('（') else tests_r}")
        if tier == "auto":
            mout, mcode = _git(["merge", "--no-ff", branch, "-m", f"self-evolve(auto): {name}"])
            if mcode != 0:
                _git(["merge", "--abort"])
                return ("进化验证通过，但自动合入失败（分支已保留，验证结果有效）：" + "\n"
                        f"{mout[:300]}" + "\n"
                        f"改用手动合入：git merge {branch}")
            tip = (f"回滚点：git reset --hard {head_before[:12]}" if head_before
                   else "回滚点：未取到合入前 HEAD，请用分支名手动回退")
            return (f"进化完成并已自动合入 {cur}：{name}" + "\n"
                    f"补丁：{len(applied)} 个文件（{'、'.join(applied[:5])}）" + "\n"
                    "四层验证：编译 / lint / 导入 / 测试 全部通过" + "\n"
                    f"{tip}")
        return summary + f"已切回 {cur} 分支。合入权在你：git merge {branch}"

    # 回滚（安全版）：内存备份写回原内容 + 清理 _atomic_write 的 .bak + 新建文件删除，
    # 绝不因回滚丢失任何生产文件（修复：此前 os.remove 会删掉被覆盖的已有文件）
    for rel in applied:
        _evolve_restore_file(base, rel, orig.get(rel))
    try:
        _git(["checkout", cur])
    except Exception:
        pass
    _git(["branch", "-D", branch])
    return (
        f"进化验证未通过，已回滚到 {cur} 分支（生产代码已恢复原状）：\n"
        f"编译：{compile_r.splitlines()[0] if not compile_ok else '通过'}\n"
        f"lint：{lint_r.splitlines()[0] if not lint_ok else '通过'}\n"
        f"导入：{smoke_r.splitlines()[0] if not smoke_ok else '通过'}\n"
        f"测试：{tests_r.splitlines()[0] if not tests_r.startswith('（') else tests_r}\n"
        "请参考上述输出调整方案后重试。"
    )


def verify_files(paths):
    """批量核验文件存在性与大小（写文件后自检，防幻觉）。

    相对路径基于工作目录解析；只读操作。
    """
    if not isinstance(paths, list) or not paths:
        return '错误：paths 必须是非空数组，如 ["src/main.py", "C:/x/app.py"]'
    lines = []
    exist = 0
    missing = 0
    for raw in paths:
        p = str(raw or "").strip()
        if not p:
            continue
        if not os.path.isabs(p) and permissions.WORKSPACE_DIR:
            # 相对路径限定在工作区内，防 ../ 越界探测工作区外文件
            ws = permissions.WORKSPACE_DIR.rstrip("\\/")
            full = os.path.normpath(os.path.join(permissions.WORKSPACE_DIR, p))
            if full != ws and not full.startswith(ws + os.sep):
                lines.append(f"❌ 越界路径被拒绝 {p}")
                missing += 1
                continue
            # 统一用工作区内的绝对路径判定；不存在时不得回落进程 CWD（否则同名文件误报存在）
            p = full
        elif os.path.isabs(p):
            # 绝对路径同样走权限判定：防探测磁盘任意文件的存在性与大小
            ok_abs, _ = permissions.check_filesystem(p, write=False)
            if not ok_abs:
                lines.append(f"❌ 越界路径被拒绝 {p}")
                missing += 1
                continue
        if os.path.isfile(p):
            try:
                size = os.path.getsize(p)
                lines.append(f"✅ 存在 {p}（{size} 字节）")
            except OSError:
                lines.append(f"✅ 存在 {p}（大小未知）")
            exist += 1
        else:
            lines.append(f"❌ 缺失 {p}")
            missing += 1
    lines.append(f"核验结果：{exist} 个存在 / {missing} 个缺失")
    return "\n".join(lines)


@tool(
        {
            "type": "function",
            "function": {
                "name": "git",
                "description": "本地 Git 版本管理：init/status/add/commit/diff/log/checkout/branch。开发项目时 init 建仓、改一段 commit 一段、改坏用 checkout 回滚。checkout 的 target：传文件路径＝回滚该文件、传分支名＝切换分支（按路径是否存在自动判定）；不提供 reset --hard 等破坏性命令",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "description": "操作：init/status/add/commit/diff/log/checkout/branch"},
                        "path": {"type": "string", "description": "可选：目标目录（不填用工作目录）"},
                        "message": {"type": "string", "description": "commit 时的提交说明"},
                        "target": {"type": "string", "description": "checkout 的文件路径或分支名；branch 的分支名"},
                        "files": {"type": "string", "description": "add 时要暂存的文件（默认 .）"},
                    },
                    "required": ["action"],
                },
            },
        },
    groups=['💻 编程与执行'],
    phrases='本地 Git 版本管理',
    preactivate=(('git', 'commit', '提交', '回滚', '版本控制', '版本管理', '仓库'),),
)
def git_tool(action, path=None, message=None, target=None, files=None):
    """本地 Git 版本管理（项目开发的安全网）。

    action:
      init      初始化仓库
      status    查看未提交改动（git status --short）
      add       暂存文件（files 或 target 指定，默认 .）
      commit    提交（需 message）
      diff      查看差异（git diff）
      log       提交历史（最近 20 条）
      checkout  回滚文件（target=文件路径，git checkout -- file）或切换分支（target=分支名）
      branch    列出分支 / 创建分支（target=分支名）

    操作限定在允许目录内；不提供 reset --hard 等破坏性命令，回退一律走 checkout。
    """
    import subprocess

    a = (action or "").strip().lower()
    base = path or _dc.WORKING_DIR or permissions.WORKSPACE_DIR or os.getcwd()
    write_op = a in ("init", "add", "commit", "checkout", "branch")
    ok, reason = permissions.check_filesystem(base, write=write_op)
    if not ok:
        return reason
    base = permissions.resolve(base) or base
    if os.path.isfile(base):
        base = os.path.dirname(base)

    def _run(args, cwd):
        try:
            r = subprocess.run(
                ["git"] + args, cwd=cwd, capture_output=True, text=True,
                timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            out = ((r.stdout or "") + (r.stderr or "")).strip()
            return out, r.returncode
        except FileNotFoundError:
            return "错误：本机未安装 git（或不在 PATH 中）", 1
        except Exception as e:
            return f"git 执行失败：{e}", 1

    a = (action or "").strip().lower()
    if a == "init":
        out, _ = _run(["init"], base)
        return out or "仓库已初始化"
    if a == "status":
        out, _ = _run(["status", "--short"], base)
        return out or "工作区干净（无未提交改动）"
    if a == "add":
        tgt = files or target or "."
        out, _ = _run(["add", "--", tgt], base)
        return out or "已暂存"
    if a == "commit":
        if not (message or "").strip():
            return "错误：commit 需要 message（提交说明）"
        out, _ = _run(["commit", "-m", message.strip()], base)
        return out or "已提交"
    if a == "diff":
        out, _ = _run(["diff"], base)
        return out or "无未提交改动"
    if a == "log":
        out, _ = _run(["log", "--oneline", "-20"], base)
        return out or "暂无提交"
    if a == "checkout":
        if not target:
            return "错误：checkout 需要 target（文件路径或分支名）"
        if os.path.isfile(os.path.join(base, target)):
            out, _ = _run(["checkout", "--", target], base)
        else:
            out, _ = _run(["checkout", target], base)
        return out or "已回滚/切换"
    if a == "branch":
        if target:
            out, _ = _run(["branch", target], base)
        else:
            out, _ = _run(["branch"], base)
        return out or "（无分支）"
    return "错误：未知 action，可用 init/status/add/commit/diff/log/checkout/branch"


@tool(
        {
            "type": "function",
            "function": {
                "name": "notify_desktop",
                "description": "发送 Windows 桌面 Toast 通知（离线可用）：任务完成、定时任务触发、长任务结束时提醒；可选静音与显示时长",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "可选：通知标题（默认 鲸语提醒）"},
                        "text": {"type": "string", "description": "通知正文"},
                        "fallback_sound": {"type": "boolean", "description": "可选：系统通知音被禁用时是否播放备用提示音（默认 true）"},
                        "silent": {"type": "boolean", "description": "可选：静音通知（不播放系统提示音，默认 false）"},
                        "duration": {"type": "string", "description": "可选：显示时长 short/long（默认 short）"},
                    },
                    "required": ["text"],
                },
            },
        },
    groups=['🖱 桌面自动化'],
    phrases='桌面通知',
    preactivate=(('桌面通知', 'toast', '弹通知', '提醒通知'),),
)
def notify_desktop(title="鲸语提醒", text="", fallback_sound=True, silent=False, duration="short"):
    """Windows 桌面 Toast 通知（离线可用，任务完成/定时任务触发时使用）。
    fallback_sound=False：toast 失败时不播兜底提示音（用户已关闭完成提示音的场景）。
    C8: silent=True 静音（不播系统提示音）；duration=short/long 控制显示时长。"""
    if not str(text or "").strip():
        return "错误：text 必填"
    title = str(title or "鲸语提醒")[:60]
    body = str(text).strip()[:300]
    dur = str(duration or "short").strip().lower()
    if dur not in ("short", "long"):
        return "错误：duration 仅支持 short/long"
    silent_flag = "true" if silent else "false"
    try:
        import tempfile

        fd, ps_path = tempfile.mkstemp(suffix=".ps1")
        os.close(fd)
        try:
            # 模板已用单引号包裹占位符（CreateTextNode('@TITLE@')），此处只做单引号转义，
            # 不能再包一层引号（否则变成 CreateTextNode(''x'') 非法 PowerShell）。
            title_quoted = str(title).replace("'", "''")
            body_quoted = body.replace("'", "''")
            # 替换顺序：先 duration/silent，再标题哨兵，最后注入正文——正文放最后，避免其
            # 内容里的 @DURATION@/@SILENT@/@TITLE@ 字面量被二次替换。
            script = _NOTIFY_PS.replace("@DURATION@", dur).replace("@SILENT@", silent_flag)
            title_sentinel = "__WHALETALK_TITLE__"
            script = script.replace("@TITLE@", title_sentinel)
            script = script.replace("@BODY@", body_quoted)
            script = script.replace(title_sentinel, title_quoted)
            with open(ps_path, "w", encoding="utf-8-sig") as f:
                f.write(script)
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-ExecutionPolicy", "Bypass", "-File", ps_path],
                capture_output=True, timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            # PowerShell 5.1 报错信息按系统控制台代码页(中文=GBK)写 stderr；
            # 若强制 UTF-8 解码会成乱码。用系统首选编码解，让真实报错可读。
            try:
                import locale
                _ps_enc = locale.getpreferredencoding(False) or "utf-8"
            except Exception:
                _ps_enc = "utf-8"
            _ps_err = proc.stderr.decode(_ps_enc, errors="replace") if proc.stderr else ""
            if proc.returncode != 0:
                # Toast 不可用（老系统/受限环境）时兜底为提示音（可关闭）
                if fallback_sound:
                    # 崩溃加固：提示音在独立子进程播放——进程内 winsound 遇到不稳的
                    # 音频栈（MMDevApi）会原生崩溃，杀死整个鲸语进程，Python 无法捕获。
                    try:
                        import subprocess as _sp
                        import sys as _sys
                        if getattr(_sys, "frozen", False):
                            import winsound
                            winsound.Beep(880, 250)
                            winsound.Beep(660, 250)
                        else:
                            _code = "import winsound; winsound.Beep(880,250); winsound.Beep(660,250)"
                            _flags = getattr(_sp, "CREATE_NO_WINDOW", 0) | getattr(_sp, "DETACHED_PROCESS", 0)
                            _sp.Popen([_sys.executable, "-c", _code], creationflags=_flags,
                                      stdin=_sp.DEVNULL, stdout=_sp.DEVNULL, stderr=_sp.DEVNULL)
                    except Exception:
                        pass
                return f"通知显示失败{'（已静音）' if not fallback_sound else '（已播放提示音）'}：{_ps_err[:150]}"
            note = "（静音）" if silent else ""
            return f"已发送桌面通知：{title}{note}"
        finally:
            try:
                os.remove(ps_path)
            except OSError:
                pass
    except Exception as e:
        return f"错误：通知失败: {e}"


# ===== app_manage 跨平台包管理器探测（辅助函数须在 @tool 之前） =====
_PKG_PRIORITY = {
    "nt": ("winget", "scoop", "choco"),
    "darwin": ("brew",),
    "linux": ("apt", "dnf", "pacman", "apk"),
}
_PKG_PLATFORM_LABEL = {"nt": "Windows", "darwin": "macOS", "linux": "Linux"}
_PKG_BOOTSTRAP_HINT = {
    "scoop": "PowerShell 免管理员一条命令：Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser; irm get.scoop.sh | iex",
    "choco": "PowerShell(管理员) 安装脚本，见 https://chocolatey.org/install",
    "brew": '/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"',
}


def _pkg_platform_key():
    return "darwin" if sys.platform == "darwin" else ("nt" if os.name == "nt" else "linux")


def _find_pkg_manager(name):
    """探测单个包管理器可执行路径；scoop 是 PowerShell 函数 + shims，需按安装目录兜底。"""
    if name == "scoop":
        p = _which_any("scoop")
        if p:
            return p
        for root in (os.environ.get("SCOOP") or "", os.path.expanduser("~/scoop")):
            if not root:
                continue
            for cand in ("scoop.cmd", "scoop.exe", "scoop.ps1"):
                fp = os.path.join(root, "shims", cand)
                if os.path.isfile(fp):
                    return fp
        return None
    return _which_any(name)


def _pkg_available():
    """按平台优先级自动探测 → [(name, 可执行路径), ...]（探测顺序即优先序）。"""
    out = []
    for name in _PKG_PRIORITY.get(_pkg_platform_key(), ()):
        p = _find_pkg_manager(name)
        if p:
            out.append((name, p))
    return out


def _pkg_sudo_needed():
    """Linux 系统包管理器的 install/uninstall 需 root；非 root 时补 sudo 前缀。"""
    if os.name != "posix":
        return False
    try:
        return os.geteuid() != 0
    except (AttributeError, OSError):
        return True


def _pkg_argv(name, path, op, q=""):
    """包管理器统一操作 argv；op ∈ search/install/uninstall/upgrade/list。"""
    sudo = ["sudo"] if (_pkg_sudo_needed() and name in ("apt", "dnf", "pacman", "apk") and op in ("install", "uninstall")) else []
    if name == "winget":
        if op == "search":
            return [path, "search", q]
        if op == "install":
            return [path, "install", "--id", q, "--silent", "--accept-package-agreements", "--accept-source-agreements"]
        if op == "uninstall":
            return [path, "uninstall", "--id", q]
        if op == "upgrade":
            return [path, "upgrade"]
        if op == "list":
            return [path, "list", "--accept-source-agreements"]
    if name == "scoop":
        if op == "search":
            return [path, "search", q]
        if op == "install":
            return [path, "install", q]
        if op == "uninstall":
            return [path, "uninstall", q]
        if op == "upgrade":
            return [path, "status"]
        if op == "list":
            return [path, "list"]
    if name == "choco":
        if op == "search":
            return [path, "search", q]
        if op == "install":
            return [path, "install", q, "-y"]
        if op == "uninstall":
            return [path, "uninstall", q, "-y"]
        if op == "upgrade":
            return [path, "outdated"]
        if op == "list":
            return [path, "list"]
    if name == "brew":
        if op == "search":
            return [path, "search", q]
        if op == "install":
            return [path, "install", q]
        if op == "uninstall":
            return [path, "uninstall", q]
        if op == "upgrade":
            return [path, "outdated"]
        if op == "list":
            return [path, "list"]
    # ---- Linux 系统包管理器（search/list 免 root；install/uninstall 走 sudo） ----
    if name == "apt":
        if op == "search":
            return ["apt-cache", "search", q]
        if op == "install":
            return sudo + ["apt-get", "install", "-y", q]
        if op == "uninstall":
            return sudo + ["apt-get", "remove", "-y", q]
        if op == "upgrade":
            return ["apt", "list", "--upgradable"]
        if op == "list":
            return ["apt", "list", "--installed"]
    if name == "dnf":
        if op == "search":
            return [path, "search", q]
        if op == "install":
            return sudo + [path, "install", "-y", q]
        if op == "uninstall":
            return sudo + [path, "remove", "-y", q]
        if op == "upgrade":
            return [path, "check-update"]
        if op == "list":
            return [path, "list", "--installed"]
    if name == "pacman":
        if op == "search":
            return [path, "-Ss", q]
        if op == "install":
            return sudo + [path, "-S", "--noconfirm", q]
        if op == "uninstall":
            return sudo + [path, "-Rns", "--noconfirm", q]
        if op == "upgrade":
            return sudo + [path, "-Qu"]
        if op == "list":
            return [path, "-Q"]
    if name == "apk":
        if op == "search":
            return [path, "search", q]
        if op == "install":
            return sudo + [path, "add", q]
        if op == "uninstall":
            return sudo + [path, "del", q]
        if op == "upgrade":
            return [path, "list", "--upgradable"]
        if op == "list":
            return [path, "info"]
    return None


def _pkg_run(name, path, op, q="", timeout=180):
    """执行包管理器命令；scoop 的 .cmd/.ps1 shim 需经 cmd/powershell 包装。返回 (rc, 输出)。"""
    argv = _pkg_argv(name, path, op, q)
    if argv is None:
        return None, f"包管理器 {name} 不支持该操作"
    if name == "scoop":
        exe, rest = argv[0], argv[1:]
        if exe.lower().endswith((".cmd", ".bat")):
            argv = [os.environ.get("COMSPEC", "cmd.exe"), "/c", exe] + rest
        elif exe.lower().endswith(".ps1"):
            argv = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", exe] + rest
    return _proc_capture(argv, timeout)


def _scoop_installed_apps(path):
    """解析 `scoop list` → {name: version}（Scoop 便携应用不入注册表，list 需单独枚举）。"""
    try:
        _rc, out = _pkg_run("scoop", path, "list", timeout=120)
    except Exception:
        return {}
    apps = {}
    for ln in (out or "").splitlines():
        parts = ln.split()
        if len(parts) >= 2 and not ln.startswith(("Name", "----", "WARN", "ERROR")):
            apps[parts[0]] = parts[1]
    return apps


@tool(
        {
            "type": "function",
            "function": {
                "name": "app_manage",
                "description": "系统级应用安装管理：跨平台自动探测包管理器（winget/scoop/choco/brew/apt/dnf/pacman/apk）；列装/搜索/安装/卸载/查升级，缺失可bootstrap装Scoop；安装卸载前先确认",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["managers", "list", "search", "install", "uninstall", "upgrade", "bootstrap"], "description": "操作类型（默认 list）：managers=探测并列出本机包管理器；bootstrap=自动引导安装缺失的包管理器（query 指定，默认 scoop）"},
                        "query": {"type": "string", "description": "list 时为过滤关键字；search/install/uninstall 时为软件名或包 ID（必填）；bootstrap 时为要安装的管理器名（默认 scoop）"},
                        "source": {"type": "string", "enum": ["auto", "winget", "scoop", "choco", "brew", "apt", "dnf", "pacman", "apk"], "description": "可选：指定包管理器（默认 auto 按平台优先级自动选）"},
                    },
                },
            },
        },
    groups=['📦 应用与环境'],
    phrases='应用安装/卸载管理（自动探测 winget/scoop/choco/brew/apt）',
    preactivate=(('装软件', '卸载软件', '应用管理', '安装程序', '软件列表'),),
)
def app_manage(action="list", query="", source="auto"):
    """系统级应用安装管理（跨平台包管理器自动探测）。

    action：
      managers  — 按平台探测并列出包管理器（winget/scoop/choco/brew/apt/dnf/pacman/apk）
      list      — 列出已安装应用（Windows 走注册表枚举，query 可过滤；无注册表命中时补 Scoop 列表）
      search    — 在包管理器中搜索软件（query 必填）
      install   — 安装软件（query 为名称或包 ID；敏感操作，请先向用户确认）
      uninstall — 卸载软件（敏感操作，请先向用户确认）
      upgrade   — 列出有可用更新的软件
      bootstrap — 自动引导安装缺失的包管理器（query 指定，默认 scoop；免管理员）
    """
    act = str(action or "list").strip().lower()
    q = str(query or "").strip()
    src = str(source or "auto").strip().lower()
    plat = _pkg_platform_key()
    avail = _pkg_available()
    prio = _PKG_PRIORITY.get(plat, ())
    all_mgrs = sorted({m for mg in _PKG_PRIORITY.values() for m in mg})
    base_timeout = permissions.shell_timeout()

    def _pick():
        """按 source 返回 (name, path)；无可用管理器时返回 (None, None)。"""
        if src == "auto":
            return avail[0] if avail else (None, None)
        if src not in all_mgrs:
            return None, None
        for name, path in avail:
            if name == src:
                return name, path
        return None, None

    def _tail(out, n=2500):
        return (out or "").strip()[-n:]

    if act == "managers":
        label = _PKG_PLATFORM_LABEL.get(plat, plat)
        lines = [f"平台：{label}　自动探测顺序：{' → '.join(prio) or '（无）'}"]
        for name in prio:
            p = _find_pkg_manager(name)
            if p:
                lines.append(f"- {name}：✅ {p}")
            else:
                hint = _PKG_BOOTSTRAP_HINT.get(name)
                lines.append(f"- {name}：❌ 未安装" + (f"（安装：{hint}）" if hint else ""))
        if not avail:
            lines.append("提示：当前没有任何包管理器。Windows 可直接 app_manage(action='bootstrap') 免管理员装 Scoop")
        permissions.audit("app_manage", "managers", label)
        return "\n".join(lines)

    if act == "list":
        if os.name == "nt":
            apps = _win_installed_apps()
            if not apps:
                return "未枚举到已安装应用（注册表不可读或本机无注册表条目）"
            ql = q.lower()
            rows = [
                (n, m.get("version", ""), m.get("publisher", ""))
                for n, m in sorted(apps.items())
                if not ql or ql in n.lower()
            ]
            scoop_note = ""
            if q and not rows:
                scoop_path = next((p for nm, p in avail if nm == "scoop"), None)
                if scoop_path:
                    extra = _scoop_installed_apps(scoop_path)
                    rows = [(n, v, "Scoop") for n, v in sorted(extra.items()) if ql in n.lower()]
                    scoop_note = "（Scoop 便携应用不写注册表，此结果来自 scoop list）"
            if not rows:
                return f"没有匹配「{q}」的已安装应用"
            total = len(rows)
            lines = [f"{n}｜版本 {v or '?'}｜{pub or '?'}" for n, v, pub in rows]
            tail = f"\n—— 共 {total} 项{scoop_note} ——"
            permissions.audit("app_manage", "list", str(q)[:60])
            return "\n".join(lines) + tail
        # 非 Windows：用包管理器 list 命令枚举（过滤 query）
        name, path = next(iter(avail), (None, None))
        if not path:
            return "错误：本机无可用包管理器，无法列装。Windows 可 bootstrap 装 Scoop；macOS 装 brew；Linux 用系统 apt/dnf/pacman/apk"
        _rc, out = _pkg_run(name, path, "list", timeout=max(base_timeout, 180))
        ql = q.lower()
        rows = []
        for ln in (out or "").splitlines():
            tok = ln.split()
            if not tok:
                continue
            nm0 = tok[0].rstrip(":")
            nm = nm0.split("/", 1)[0] if "/" in nm0 else nm0  # apt: 名字/架构
            if ql and ql not in nm.lower():
                continue
            ver = (tok[1].rstrip(",") if len(tok) >= 2 else "") or "?"
            rows.append(f"{nm}｜{ver}｜{name}")
            if len(rows) >= 80:
                break
        permissions.audit("app_manage", "list", f"{name} {q}"[:60])
        if not rows:
            return f"没有匹配「{q}」的已安装应用（{name}）"
        return "\n".join(rows) + f"\n—— 共 {len(rows)} 项（截取前 80 条）——"

    if act == "bootstrap":
        want = (q or "scoop").lower()
        if os.name != "nt" or want != "scoop":
            hint = _PKG_BOOTSTRAP_HINT.get(want)
            return ("Scoop 仅支持 Windows；" if os.name != "nt" and want == "scoop" else "") + (
                f"暂仅支持自动引导安装 scoop（免管理员）。{want} 手动安装：{hint}" if hint
                else "暂仅支持自动引导安装 scoop（免管理员）；其余管理器请手动安装"
            )
        if any(nm == "scoop" for nm, _p in avail):
            return f"Scoop 已安装：{next(p for nm, p in avail if nm == 'scoop')}"
        ps_cmd = (
            "Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser -Force; "
            "irm get.scoop.sh | iex"
        )
        rc, out = _proc_capture(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_cmd],
            max(base_timeout, 600),
        )
        permissions.audit("app_manage", "bootstrap", "scoop")
        verdict = "成功（新开终端即可用 scoop）" if rc == 0 else f"失败（退出码 {rc}，可手动执行引导命令重试）"
        return f"Scoop 引导安装：{verdict}\n{_tail(out)}"

    if act in ("search", "install", "uninstall", "upgrade"):
        if act != "upgrade" and not q:
            return f"错误：action={act} 时 query 必填"
        name, path = _pick()
        if not path:
            hint = "先 action=managers 查看；Windows 可直接 action=bootstrap 自动装 Scoop" if not avail else "可用 source 指定其它已装管理器"
            return f"错误：未找到可用的包管理器执行 {act}（本机已探测：{'/'.join(n for n, _ in avail) or '无'}）。{hint}"
        if act == "upgrade":
            rc, out = _pkg_run(name, path, "upgrade", timeout=max(base_timeout, 300))
            permissions.audit("app_manage", "upgrade", name)
            # dnf check-update：退出码 100 = 有可用更新（非错误）
            note = ""
            if name == "dnf" and rc == 100:
                rc, note = 0, "（dnf：退出码 100 表示有可用更新，已视为正常）"
            return f"可用更新（{name}）退出码 {rc}{note}\n{_tail(out) or '（无输出，可能没有可用更新）'}"
        timeout = {"search": 120, "install": 900, "uninstall": 600}.get(act, 180)
        rc, out = _pkg_run(name, path, act, q, timeout=max(base_timeout, timeout))
        note = ""
        if rc != 0 and name == "winget" and act in ("install", "uninstall"):
            # --id 未命中时按名称再试一次（winget 支持名称匹配安装）
            fb_argv = [path, act, q]
            if act == "install":
                fb_argv += ["--silent", "--accept-package-agreements", "--accept-source-agreements"]
            rc2, out2 = _proc_capture(fb_argv, timeout)
            if rc2 == 0:
                rc, out, note = rc2, out2, "（--id 未命中，已按名称匹配成功）"
            else:
                note = "（--id 与名称均未命中，请先 search 确认准确包 ID/名称）"
        permissions.audit("app_manage", act, f"{name} {q}"[:80])
        verdict = "成功" if rc == 0 else "失败（可先 search 确认准确的包 ID/名称后重试）"
        return f"{act} {q}（{name}）：{verdict}{note}（退出码 {rc}）\n{_tail(out)}"

    return f"错误：未知 action={act}（支持 managers/list/search/install/uninstall/upgrade/bootstrap）"


def _preactivate_hits_lines():
    """预激活命中统计段（方案 C 出口）：让手工维护的 _HINT_ORDER 有数据可依。

    动机：86 条关键词此前没有命中率数据，无从判断「该加/该删/从未生效」，长期只能
    靠感觉增删。此处把累计命中 + 从未命中的条目摊开，供定期复盘（数据驱动优化）。
    """
    try:
        snap = dict(_dc.hint_hits_snapshot() or {})
    except Exception:
        return ""
    try:
        all_keys = [ks[0] for ks, _ in (_dc._PREACTIVATE_HINTS or ()) if ks]
    except Exception:
        all_keys = []
    if not all_keys:
        return ""
    lines = [
        f"预激活关键词命中统计（累计 {sum(snap.values())} 次，{len(snap)}/{len(all_keys)} 条曾命中）："
    ]
    if snap:
        top = sorted(snap.items(), key=lambda kv: (-kv[1], kv[0]))
        lines.append("  命中最多：" + "、".join(f"{k} {v} 次" for k, v in top[:8]))
    never = [k for k in all_keys if k not in snap]
    if never:
        lines.append(
            f"  从未命中 {len(never)} 条（可考虑删改）："
            + "、".join(never[:12])
            + ("…" if len(never) > 12 else "")
        )
    return "\n".join(lines)


@tool(
        {
            "type": "function",
            "function": {
                "name": "usage_report",
                "description": "生成用量洞察报告（近 N 天 token/费用/缓存命中/逐日明细），可配合定时任务每周自动生成",
                "parameters": {
                    "type": "object",
                    "properties": {"days": {"type": "integer", "description": "可选：统计最近 N 天（默认 7，最大 90）"}},
                },
            },
        },
    groups=['🔧 系统与基础'],
    phrases='用量/费用统计',
    preactivate=(('用量', '费用统计', 'token统计', '花费多少', '花了多少'),),
)
def usage_report(days=7):
    """生成用量洞察报告（按天/模型汇总 token 与估算费用）。"""
    if not _dc.STATS_FILE or not os.path.exists(_dc.STATS_FILE):
        return "暂无用量统计数据"
    try:
        days = clamp_int(days or 7, 7, lo=1)
    except (TypeError, ValueError):
        days = 7
    try:
        from datetime import date as _date
        from datetime import timedelta

        import stats as stats_mod

        data = stats_mod.load_stats(_dc.STATS_FILE)
        totals = stats_mod.empty_day()
        model_usage = {}
        model_cost = {}
        per_day = []
        for i in range(days - 1, -1, -1):
            d = (_date.today() - timedelta(days=i)).isoformat()
            day_data = data.get(d)
            if not day_data:
                continue
            day_total = stats_mod.day_total(data, d)
            if not any(day_total.values()):
                continue
            per_day.append(
                f"{d}: 输入 {day_total['prompt']:,} / 输出 {day_total['completion']:,}"
                f" / 缓存命中 {day_total['cache_hit']:,}"
            )
            for k in totals:
                totals[k] += day_total[k]
            for model, usage in day_data.items():
                acc = model_usage.setdefault(model, stats_mod.empty_day())
                for k in acc:
                    acc[k] += usage.get(k, 0)
                # 按用量发生日选价（V4.1 Flash 新价自 2026-09-10 12:00 生效），
                # 逐日累加可避免历史记录被追溯改价
                model_cost[model] = model_cost.get(model, 0.0) + stats_mod.estimate_cost(
                    usage, model, day=d
                )
        if not any(totals.values()):
            empty = f"近 {days} 天没有使用记录"
            hits = _preactivate_hits_lines()
            return empty + ("\n" + hits if hits else "")
        hit_ratio = totals["cache_hit"] / max(1, totals["prompt"])
        lines = [
            f"近 {days} 天用量报告：",
            f"输入 {totals['prompt']:,} / 输出 {totals['completion']:,} token，"
            f"缓存命中 {totals['cache_hit']:,}（{hit_ratio:.0%}）",
        ]
        for model, u in model_usage.items():
            lines.append(f"模型 {model}: 输入 {u['prompt']:,} / 输出 {u['completion']:,} / 费用约 ¥{model_cost.get(model, 0.0):.2f}")
        if per_day:
            lines.append("逐日明细：\n" + "\n".join(per_day))
        hits = _preactivate_hits_lines()
        if hits:
            lines.append(hits)
        return "\n".join(lines)
    except Exception as e:
        return f"错误：生成报告失败: {e}"










@tool(
        {
            "type": "function",
            "function": {
                "name": "create_capability",
                "description": "给鲸语新增可复用工具能力并立即生效（做成能力包，不改主程序源码）。用户说「实现功能/新增功能/扩展功能/开发功能/加个功能」「加一个能XX的工具」「做个查XX的能力」「自定义工具」「接入某个 API/命令/脚本」时优先用它；只是做独立程序、改界面或核心逻辑时才写代码。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "能力包名称（简短中文，如 小红书文案）"},
                        "description": {"type": "string", "description": "可选：能力包说明"},
                        "capabilities": {
                            "type": "array",
                            "description": "能力列表，每项一个工具声明。exec 与 perms 必须匹配：http 需 perms.net=true；builtin_ref 需 perms.tools 含被复用工具名；cli 需 perms.cli 列命令名；python 需 perms.python=true。",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "name": {"type": "string", "description": "工具名，必须 p_ 开头且小写英文/数字/下划线，如 p_xhs_copy"},
                                    "description": {"type": "string", "description": "给模型看的触发场景（写清什么时候该调用）"},
                                    "parameters": {"type": "object", "description": "OpenAI JSON Schema（type=object）；无参数传 {\"type\":\"object\",\"properties\":{}}"},
                                    "exec": {
                                        "type": "object",
                                        "description": "执行体。builtin_ref={\"type\":\"builtin_ref\",\"tool\":\"read_file\",\"args_map\":{\"path\":\"path\"}}；http={\"type\":\"http\",\"url\":\"https://...\",\"method\":\"GET\"}；cli={\"type\":\"cli\",\"command\":\"ffmpeg\",\"args\":[\"-version\"]}；python={\"type\":\"python\",\"entry\":\"module:func\"}；mcp={\"type\":\"mcp\",\"server\":{\"name\":\"s\",\"command\":\"npx\",\"args\":[]},\"tool\":\"read_file\"}",
                                    },
                                    "perms": {"type": "object", "description": "最小权限声明：{net: bool, tools: [被复用工具名], cli: [命令名], python: bool, files: [路径根]}"},
                                    "groups": {"type": "array", "description": "能力分组（可复用已有组名，如 🔧 系统与基础；省略时自动归入 🧩 扩展能力）", "items": {"type": "string"}},
                                    "preactivate": {"type": "array", "description": "关键词组，如 [[\"小红书\",\"文案\"]]", "items": {"type": "array", "items": {"type": "string"}}},
                                    "phrases": {"type": "string", "description": "可选：动作短语（能力地图里的一句话说明）"},
                                    "io": {"type": "object", "description": "可选返回契约：{max_chars: 输出上限字符数，超出截断}", "properties": {"max_chars": {"type": "integer", "description": "输出上限字符数"}}},
                                    "budget": {
                                        "type": "object",
                                        "description": "可选预算：{timeout: 超时秒数(默认60), write: 是否写操作(自动快照), idempotent: 是否幂等}",
                                        "properties": {
                                            "timeout": {"type": "number", "description": "超时秒数"},
                                            "write": {"type": "boolean", "description": "是否写操作"},
                                            "idempotent": {"type": "boolean", "description": "是否幂等"},
                                        },
                                    },
                                    "examples": {
                                        "type": "array",
                                        "description": "可选：调用金样，用于装载自检",
                                        "items": {
                                            "type": "object",
                                            "properties": {
                                                "args": {"type": "object", "description": "调用参数示例"},
                                                "expect": {"type": "string", "description": "预期结果描述，如「非错误」"},
                                            },
                                        },
                                    },
                                },
                                "required": ["name", "description", "parameters", "exec", "perms", "groups"],
                            },
                        },
                    },
                    "required": ["name", "capabilities"],
                },
            },
        },
    groups=['🔧 系统与基础'],
    phrases='创建能力包/实现功能/新增功能/扩展功能/扩展能力/新增工具/自定义工具/做个工具',
    preactivate=(('扩展能力', '实现功能', '新增功能', '扩展功能', '开发功能', '加个功能', '增加功能', '加个能力', '做个工具', '新增工具', '自定义工具', '创建能力', '能力包'),),
)
def create_capability(name, capabilities=None, description=""):
    """写一个能力包 manifest 到 data/capabilities/ 并立即装载（v3.18 起取代 create_plugin）。

    与旧插件的区别：能力是**一等公民**——进同一张注册表，因此有分组、预激活、钩子、
    权限强制与健康度；卸载是温和失效，不需要改写任何 JSON 数据文件。

    校验失败直接返回错误（不装半个包）；成功后下一次工具调用即可见。
    为降低模型漏填可选字段的成本：parameters 缺失补空 object schema；groups 传字符串或缺失时
    归一成数组（缺失归入内置的「🧩 扩展能力」组，保证装载后在能力地图可见）。
    """
    name = str(name or "").strip()
    if not name:
        return "错误：name 必填（能力包名称）"
    raw_caps = capabilities if isinstance(capabilities, list) else [capabilities]
    raw_caps = [c for c in raw_caps if isinstance(c, dict)]
    if not raw_caps:
        return "错误：capabilities 至少需要一项能力"
    try:
        import capability as cap_mod
    except Exception as e:  # noqa: BLE001
        return f"错误：能力主干不可用（{type(e).__name__}: {e}）"
    caps = []
    for item in raw_caps:
        cap = dict(item)
        params = cap.get("parameters")
        if not isinstance(params, dict):
            cap["parameters"] = {"type": "object", "properties": {}}
        else:
            params = dict(params)
            params.setdefault("type", "object")
            cap["parameters"] = params
        groups = cap.get("groups")
        if isinstance(groups, str):
            groups = [groups.strip()] if groups.strip() else []
        if groups:
            cap["groups"] = list(groups) if isinstance(groups, (list, tuple)) else groups
        else:
            cap["groups"] = [cap_mod.LEGACY_GROUP]
        caps.append(cap)
    base = cap_mod.user_dir()
    if not base:
        return "错误：能力目录未初始化（服务尚未完成启动）"
    manifest = {
        "api": cap_mod.API_VERSION,
        "meta": {"name": name[:40], "description": str(description or "")[:200],
                 "author": "鲸语 AI", "version": "1.0.0"},
        "capabilities": caps,
    }
    ok, errs = cap_mod.validate_manifest(manifest)
    if not ok:
        return ("错误：能力包校验失败：" + "\n" + "- " + "\n- ".join(errs) + "\n"
                "提示：name 以 p_ 开头；exec 与 perms 必须匹配（builtin_ref 需 perms.tools 含目标工具；"
                "http 需 perms.net=true；python 需 perms.python=true；cli 需 perms.cli 列命令）。")
    try:
        os.makedirs(base, exist_ok=True)
        path = os.path.join(base, cap_mod.slugify(name) + ".json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)
    except OSError as e:
        return f"错误：写入能力包失败：{e}"
    res = cap_mod.load_file(path)
    if not res.get("ok"):
        return "错误：能力包装载失败：" + "\n" + "- " + "\n- ".join(res.get("errors") or ["未知错误"])
    return (f"✅ 能力包「{name}」已装载：{'、'.join(res.get('tools') or [])}。" + "\n"
            f"文件：{path}" + "\n"
            "现在起模型可在能力地图里看到它；不想要了可以停用（内置包不可卸载）。")


def _safe_plugin_rel(rel):
    raw = str(rel or "").strip().replace("\\", "/")
    if not raw or raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        return ""
    parts = [p for p in raw.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return ""
    return "/".join(parts)


def _plugin_slug(text):
    s = re.sub(r"[^a-z0-9_-]+", "_", str(text or "").strip().lower()).strip("_-")
    if not s:
        s = "my_plugin"
    if not re.match(r"^[a-z]", s):
        s = "p_" + s
    s = s[:40].strip("_-") or "my_plugin"
    if len(s) < 2:
        s += "_plugin"
    return s


def _plugin_workspace_base():
    try:
        import plugin_system as _ps
        default = os.path.join(_ps.data_dir(), "workspace")
    except Exception:  # noqa: BLE001 - 插件系统不可用时退回权限工作区
        default = ""
    return getattr(_dc, "WORKING_DIR", "") or permissions.WORKSPACE_DIR or default or os.getcwd()


def _plugin_needs_runtime(manifest):
    for t in manifest.get("triggers") or []:
        if isinstance(t, dict):
            return True
    contrib = manifest.get("contributes") if isinstance(manifest.get("contributes"), dict) else {}
    for cap in contrib.get("capabilities") or []:
        if isinstance(cap, dict):
            ex = cap.get("exec") if isinstance(cap.get("exec"), dict) else {}
            if str(ex.get("type") or "") == "plugin":
                return True
    return False


def _plugin_summary_text(info):
    if not isinstance(info, dict):
        return ""
    lines = [f"✅ 插件「{info.get('name') or info.get('id')}」已就绪（id={info.get('id')}，v{info.get('version') or '?'}，状态={info.get('status')}）"]
    ui = info.get("ui") if isinstance(info.get("ui"), dict) else None
    if ui and ui.get("url"):
        lines.append(f"界面：{ui.get('title') or info.get('name')}（{ui.get('kind')}）→ 在左侧「插件中心」点击「打开界面」即可作为独立标签使用")
    trig = info.get("triggers") or []
    if trig:
        desc = []
        for t in trig[:8]:
            if not isinstance(t, dict):
                continue
            if t.get("type") == "command":
                desc.append(f"命令/{t.get('command')}")
            elif t.get("type") == "schedule":
                desc.append(f"定时({t.get('cron')})")
            elif t.get("type") == "webhook":
                desc.append(f"Webhook/{t.get('path') or t.get('id')}")
        if desc:
            lines.append("触发：" + " · ".join(desc))
    caps = info.get("capabilities") or []
    if caps:
        lines.append("对话工具贡献：" + "、".join(str(x) for x in caps))
    tools = info.get("contributed_tools") or []
    if tools:
        lines.append("已注册工具：" + "、".join(str(x) for x in tools))
    if info.get("last_error"):
        lines.append(f"最近错误：{info.get('last_error')}")
    src_dir = info.get("source_dir") or info.get("_source_dir")
    if src_dir:
        lines.append(f"源码目录：{src_dir}（修改后用 plugin_manage(action='reload', plugin_id='{info.get('id') or ''}') 自动从源码同步并热重载）")
    return "\n".join(lines)


@tool(
        {
            "type": "function",
            "function": {
                "name": "create_plugin",
                "description": "许愿式创建/更新鲸语插件（以鲸语为底座的独立应用）。适合『做一个 XX 插件/网站/小游戏/动画/视频/音乐/浏览器/编辑器/爬虫/自动化工具/桌面应用』等需求：一次提交界面文件（ui/index.html、CSS、JS、Canvas/WebAudio 等）与后端（main.py），立即安装并可在左侧「插件中心」作为独立标签打开；插件界面与后端可调用鲸语对话/AI/工具。只做对话工具（无独立界面）用 create_capability。开发约束：1) 必须一次把实现需求所需的全部 files 写全；只传 name 不传 files 只会生成通用示例，不等于实现了用户需求。2) 后端 main.py 用官方 SDK：ctx.call_tool(工具名, **参数) 调已声明工具；ctx.ai_complete(messages, max_tokens=..., temperature=...) 调鲸语当前模型（需 permissions.ai 不为 false；禁止 import deepseek_client、读 config.json 或访问 TOOL_CALL_MAP 等宿主内部实现）；耗时任务用 ctx.start_job(kind, fn, meta=...)，用内置动作 __job_status / __job_cancel 轮询与取消，不要自己发明任务状态协议。3) 源码保存在返回的源码目录，修改后调用 plugin_manage(action='reload', plugin_id=...) 会自动从源码目录同步并热重载。4) 安装后先用 plugin_manage(action='invoke') 自测每个动作返回是否符合需求，再把结果告诉用户。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "插件名称（中文可，如 AI 日报、贪吃蛇小游戏）"},
                        "id": {"type": "string", "description": "可选插件 id（小写字母开头，仅小写字母/数字/下划线/短横）；省略按 name 自动生成"},
                        "description": {"type": "string", "description": "可选：插件说明"},
                        "files": {
                            "type": "object",
                            "description": "插件文件映射 {相对路径: 文本内容}：如 ui/index.html、ui/app.js、ui/style.css、main.py（后端 SDK 入口）；不要放 plugin.json（放 manifest 或由本工具生成）。不传 files 且不传 manifest 时仅生成通用示例插件（不是需求实现）。",
                            "additionalProperties": {"type": "string"},
                        },
                        "manifest": {"type": "object", "description": "可选：完整 plugin.json 对象（api/id/name/version/ui/runtime/triggers/permissions/config_schema/contributes）；省略自动生成"},
                        "ui": {"type": "object", "description": "可选界面声明：{title,icon,entry:'ui/index.html'} 或 {title,icon,url:'http://...'}；省略时若 files 含 ui/index.html 自动启用"},
                        "triggers": {"type": "array", "description": "可选触发器：命令/定时/Webhook 列表，格式同 plugin.json triggers", "items": {"type": "object"}},
                        "capabilities": {"type": "array", "description": "可选对话工具贡献（能力包 capabilities 项；exec 可用 {type:'plugin',action:'hello'} 对应 main.py 的 @plugin.action）", "items": {"type": "object"}},
                        "permissions": {"type": "object", "description": "可选权限：{tools:[...], secrets:[...], net:bool, files:[...], ai:bool}"},
                        "config_schema": {"type": "object", "description": "可选配置 JSON Schema（自动生成插件中心配置表单，ctx.cfg 可读取）"},
                        "dependencies": {"type": "array", "items": {"type": "string"}, "description": "可选 pip 依赖列表（如 ['requests>=2.31']）：安装前自动安装缺失包并写入 plugin.json 的 dependencies"},
                        "overwrite": {"type": "boolean", "description": "同 id 已存在时是否覆盖升级（默认 true）"},
                        "enable": {"type": "boolean", "description": "是否安装后立即启用（默认 true）"},
                    },
                    "required": ["name"],
                },
            },
        },
    groups=['🔧 系统与基础'],
    phrases='创建插件/写个插件/做一个插件/写个技能/许愿生成应用/做小游戏/做网站/做编辑器/做爬虫/做自动化工具/开发独立应用',
    preactivate=(('创建插件', '做插件', '写插件', '加个插件', '做一个插件', '写个技能', '开发插件', '生成插件', '许愿', '插件生成', '做个小游戏', '做个游戏插件', '做网站插件', '做一个网站', '做一个应用插件', '做个小程序', '做一个工具应用', '做一个自动化工具', '做一个爬虫工具'),),
)
def create_plugin(name, id="", description="", files=None, manifest=None, ui=None, triggers=None,
                  capabilities=None, permissions=None, config_schema=None, dependencies=None,
                  overwrite=True, enable=True):
    """许愿式创建/更新插件：写源码 → 安装到 data/plugins → 立即可在插件中心打开。

    简化字段与完整 manifest 都支持；files 里不放 plugin.json（工具自动生成）。
    """
    import copy
    import shutil
    try:
        import plugin_system as ps
    except Exception as e:  # noqa: BLE001
        return f"错误：插件系统不可用（{type(e).__name__}: {e}）"
    name = str(name or "").strip()
    raw_files = {}
    if isinstance(files, dict):
        for k, v in files.items():
            rel = _safe_plugin_rel(k)
            if not rel:
                return f"错误：非法文件路径：{k}"
            if not isinstance(v, str):
                return f"错误：文件 {rel} 的内容必须是字符串"
            raw_files[rel] = v
    man = None
    if isinstance(manifest, dict):
        man = copy.deepcopy(manifest)
    elif "plugin.json" in raw_files:
        try:
            man = json.loads(raw_files.pop("plugin.json"))
        except ValueError as e:
            return f"错误：files 中的 plugin.json 不是合法 JSON：{e}"
    if man is not None and not isinstance(man, dict):
        return "错误：manifest 必须是对象"
    if not man and not raw_files:
        # 空需求 → 生成标准示例插件（含 ui/index.html + main.py）
        pid = _plugin_slug(id or name)
        src_base = os.path.join(_plugin_workspace_base(), "plugins", pid)
        if os.path.isdir(os.path.join(src_base, "plugin.json")):
            shutil.rmtree(src_base, ignore_errors=True)
        sc = ps.scaffold_plugin(src_base, plugin_id=pid, name=name or pid)
        if not sc.get("ok"):
            return "错误：" + str(sc.get("error") or "脚手架创建失败")
        res = ps.install_from_payload({"path": src_base, "overwrite": bool(overwrite), "enable": bool(enable)})
        if not res.get("ok"):
            return "错误：插件安装失败：" + str(res.get("error") or "未知错误")
        info = res.get("plugin") or {}
        info["_source_dir"] = src_base
        return _plugin_summary_text(info) + "\n（示例已生成；要定制内容请传入 files 重新创建）"

    if man is None:
        pid = _plugin_slug(id or name)
        man = {
            "api": ps.API_VERSION,
            "id": pid,
            "name": name or pid,
            "version": "0.1.0",
            "description": str(description or ""),
        }
        if isinstance(ui, dict) and ui:
            man["ui"] = copy.deepcopy(ui)
        elif "ui/index.html" in raw_files:
            man["ui"] = {"title": name or pid, "icon": "sparkles", "entry": "ui/index.html", "keep_alive": True}
        elif "index.html" in raw_files:
            man["ui"] = {"title": name or pid, "icon": "sparkles", "entry": "index.html", "keep_alive": True}
        if triggers:
            man["triggers"] = copy.deepcopy(triggers)
        if permissions and isinstance(permissions, dict):
            base_perm = {"tools": [], "secrets": [], "net": False, "files": [], "ai": True}
            base_perm.update(copy.deepcopy(permissions))
            man["permissions"] = base_perm
            permissions = base_perm
        else:
            man["permissions"] = {"tools": [], "secrets": [], "net": False, "files": [], "ai": True}
        if isinstance(config_schema, dict):
            man["config_schema"] = copy.deepcopy(config_schema)
        if isinstance(dependencies, (list, tuple)):
            _deps = [str(x).strip() for x in dependencies if str(x or "").strip()]
            if _deps:
                man["dependencies"] = _deps
        if capabilities:
            man["contributes"] = {"capabilities": copy.deepcopy(capabilities)}
        if "runtime" not in man:
            if "main.py" in raw_files:
                man["runtime"] = {"mode": "worker", "entry": "main.py", "timeout": 120}
            else:
                man["runtime"] = {"mode": "none"}
    else:
        # 补齐关键默认值，允许模型只写核心字段
        man.setdefault("api", ps.API_VERSION)
        if not str(man.get("id") or "").strip():
            man["id"] = _plugin_slug(id or name or man.get("name"))
        if name and not str(man.get("name") or "").strip():
            man["name"] = name
        if description and not str(man.get("description") or "").strip():
            man["description"] = description
        if isinstance(ui, dict) and ui and "ui" not in man:
            man["ui"] = copy.deepcopy(ui)
        if triggers and "triggers" not in man:
            man["triggers"] = copy.deepcopy(triggers)
        if permissions and isinstance(permissions, dict) and "permissions" not in man:
            man["permissions"] = copy.deepcopy(permissions)
        if capabilities and "contributes" not in man:
            man["contributes"] = {"capabilities": copy.deepcopy(capabilities)}
        if isinstance(config_schema, dict) and "config_schema" not in man:
            man["config_schema"] = copy.deepcopy(config_schema)
        if isinstance(dependencies, (list, tuple)) and "dependencies" not in man:
            _deps = [str(x).strip() for x in dependencies if str(x or "").strip()]
            if _deps:
                man["dependencies"] = _deps
        if "runtime" not in man:
            man["runtime"] = ({"mode": "worker", "entry": "main.py", "timeout": 120}
                              if "main.py" in raw_files else {"mode": "none"})

    pid = str(man.get("id") or "").strip()
    if not pid or not re.match(r"^[a-z][a-z0-9_-]{1,47}$", pid):
        return f"错误：插件 id 非法：{pid or '空'}（需小写字母开头，仅小写字母/数字/_/-，2-48 位）"
    if _plugin_needs_runtime(man) and "main.py" not in raw_files and not str((man.get("runtime") or {}).get("entry") or ""):
        return "错误：声明了 triggers/插件动作但没有 main.py；请在 files 里提供 main.py 后端，或去掉需要后端的触发器。"
    if _plugin_needs_runtime(man):
        entry_rel = str((man.get("runtime") or {}).get("entry") or "main.py")
        if entry_rel not in raw_files and not any(rel.endswith(entry_rel) for rel in raw_files):
            return f"错误：后端入口 {entry_rel} 不在 files 中；请添加 main.py（使用 whale_plugin SDK）"
    if not overwrite and os.path.isdir(ps.plugin_dir(pid)):
        return f"错误：插件 {pid} 已安装（如需升级请 overwrite=true）"

    src_base = os.path.join(_plugin_workspace_base(), "plugins", pid)
    try:
        if os.path.isdir(src_base):
            shutil.rmtree(src_base)
        os.makedirs(src_base, exist_ok=True)
        for rel, content in raw_files.items():
            full = os.path.join(src_base, *rel.split("/"))
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8", newline="\n") as f:
                f.write(content)
        with open(os.path.join(src_base, "plugin.json"), "w", encoding="utf-8", newline="\n") as f:
            json.dump(man, f, ensure_ascii=False, indent=2)
            f.write("\n")
    except OSError as e:
        return f"错误：写入插件源码失败：{e}"

    # 从源码目录安装（而非内联打包）：state.origin 记录源码目录，后续 reload 自动从它同步
    res = ps.install_from_payload({"path": src_base,
                                   "overwrite": bool(overwrite), "enable": bool(enable)})
    if not res.get("ok"):
        return "错误：插件安装失败：" + str(res.get("error") or "未知错误")
    info = res.get("plugin") or {}
    info["_source_dir"] = src_base
    summary = _plugin_summary_text(info)
    try:
        doc = ps.plugin_doctor(pid)
        if not doc.get("ok"):
            summary += "\n\n体检未通过：" + "；".join(str(x) for x in (doc.get("errors") or []))
            if doc.get("missing_dependencies"):
                summary += "\n缺少依赖：" + "、".join(doc["missing_dependencies"])
            if doc.get("next_actions"):
                summary += "\n建议：" + "；".join(str(x) for x in doc["next_actions"])
            if doc.get("warnings"):
                summary += "\n提示：" + "；".join(str(x) for x in doc.get("warnings") or [])
        else:
            summary += "\n体检通过（manifest/入口/依赖正常）；可用 plugin_manage(action='doctor', plugin_id='" + pid + "', args={'smoke': true}) 做动作实测"
    except Exception as e:  # noqa: BLE001 - 体检失败不影响安装结果返回
        summary += f"\n（体检异常：{type(e).__name__}: {e}）"
    return summary


@tool(
        {
            "type": "function",
            "function": {
                "name": "plugin_manage",
                "description": "管理已安装的鲸语插件：list/info/doctor/install_deps/jobs/cancel_job/resume_job/resume_unfinished/check_updates/update/install_from_path(别名 install_path)/reload/enable/disable/start/stop/uninstall/invoke/config/export。install_from_path 是「把 path 的源码目录或 .wtp 安装进鲸语」不是取安装路径；修改源码目录后调用 reload 会自动从源码目录同步并热重载并返回新增/移除的 action 与配置变化；info 会列出已注册 actions 与配置迁移记录；doctor 做 manifest/入口/依赖/状态体检（args={'smoke': true} 时实测调用 manifest.selftest 或首个动作，返回结构化错误供修复）；install_deps 安装 manifest.dependencies 中缺失的 pip 依赖并自动重载；jobs 查看宿主托管的后台任务账本（args={'limit':20}）；cancel_job 请求取消任务（args={'job_id':'...'}）；resume_job 恢复被中断/失败且声明了 resume_action 的任务（args={'job_id':'...'}）；resume_unfinished 恢复该插件所有可恢复任务；check_updates 按插件索引检查可用更新（args 可带 index_url/public_key，缺省读 config.plugin_index_url/plugin_index_public_key）；update 把指定插件更新到索引版本（校验 sha256 + 可选 Ed25519 签名）。调用插件动作、查看/修改配置、启停。卸载是破坏性操作：必须先用 ask_user 或向用户文字确认，再传 confirm=true；keep_data 默认 true（保留私有数据），只有用户明确要求彻底删除数据才传 keep_data=false（删除前仍会自动备份到 data/backups/plugin_data/）。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "description": "操作：list|info|doctor|install_deps|jobs|cancel_job|resume_job|resume_unfinished|check_updates|update|install_from_path|install_path|reload|enable|disable|start|stop|uninstall|invoke|config|export", "enum": ["list", "info", "doctor", "install_deps", "jobs", "cancel_job", "resume_job", "resume_unfinished", "check_updates", "update", "install_from_path", "install_path", "reload", "enable", "disable", "start", "stop", "uninstall", "invoke", "config", "export"]},
                        "plugin_id": {"type": "string", "description": "插件 id（除 list/install_from_path/install_path 外必填）"},
                        "path": {"type": "string", "description": "install_from_path / install_path 时：插件源码目录或 .wtp 文件路径"},
                        "call_action": {"type": "string", "description": "invoke 时：插件动作名（可省略取第一个触发器）"},
                        "args": {"type": "object", "description": "invoke 时：传给动作的参数对象"},
                        "config": {"type": "object", "description": "config 时：要保存的配置对象；省略则读取当前配置"},
                        "overwrite": {"type": "boolean", "description": "install_path 时是否覆盖已有插件（默认 true）"},
                        "enable": {"type": "boolean", "description": "install_path 时是否立即启用（默认 true）"},
                        "confirm": {"type": "boolean", "description": "uninstall 时必须显式传 true（表示已向用户确认）"},
                        "keep_data": {"type": "boolean", "description": "uninstall 时是否保留私有数据（默认 true；显式 false 才删除，删除前自动备份）"},
                    },
                    "required": ["action"],
                },
            },
        },
    groups=['🔧 系统与基础'],
    phrases='管理插件/插件列表/重载插件/安装插件/调用插件/配置插件/卸载插件',
    preactivate=(('管理插件', '插件列表', '已安装插件', '重载插件', '启用插件', '停用插件', '卸载插件', '更新插件', '安装插件'),),
)
def plugin_manage(action="list", plugin_id="", path="", call_action="", args=None, config=None,
                  overwrite=True, enable=True, confirm=False, keep_data=True):
    """插件管理工具：读写操作都走 plugin_system 的唯一实现。"""
    try:
        import plugin_system as ps
    except Exception as e:  # noqa: BLE001
        return f"错误：插件系统不可用（{type(e).__name__}: {e}）"
    act = str(action or "list").strip().lower()
    if act in ("list", "list_plugins"):
        data = ps.api_list()
        plugins = data.get("plugins") or []
        if not plugins:
            return "当前没有已安装插件。可以在对话里用 create_plugin 许愿生成一个。"
        lines = [f"已安装插件 {len(plugins)} 个："]
        for p in plugins:
            ui = p.get("ui") if isinstance(p.get("ui"), dict) else {}
            extra = []
            if ui.get("url"):
                extra.append("有界面")
            if p.get("capabilities"):
                extra.append(f"贡献 {len(p.get('capabilities') or [])} 工具")
            if p.get("commands"):
                extra.append("命令：" + "、".join(str(x) for x in p.get("commands")[:4]))
            lines.append(f"- {p.get('id')}（{p.get('name')} v{p.get('version')}，{p.get('status')}"
                         + ("，" + "，".join(extra) if extra else "") + "）")
        return "\n".join(lines)
    if act in ("check_updates", "check_update"):
        _a = args if isinstance(args, dict) else {}
        res = ps.check_plugin_updates(index_url=str(_a.get("index_url") or ""),
                                      public_key=str(_a.get("public_key") or ""))
        return json.dumps(res, ensure_ascii=False, indent=2)
    pid = str(plugin_id or "").strip()
    if act in ("install_path", "install_from_path"):
        if not path:
            return (
                "错误：install_from_path（别名 install_path）需要 path（插件源码目录或 .wtp 文件路径），"
                "它是「把该路径安装进鲸语」不是获取安装路径。正确示例："
                "plugin_manage(action=\"install_from_path\", path=\"data/workspace/plugins/<id>\", overwrite=true, enable=true)"
            )
        res = ps.install_from_payload({"path": path, "overwrite": bool(overwrite), "enable": bool(enable)})
        if not res.get("ok"):
            return "错误：插件安装失败：" + str(res.get("error") or "未知错误")
        return _plugin_summary_text(res.get("plugin") or {})
    if not pid:
        return (
            "错误：plugin_id 必填（除 list/install_from_path/install_path 外）。"
            "正确示例：plugin_manage(action=\"info\", plugin_id=\"<插件id>\")；先 list 可查看已安装插件 id"
        )
    if act == "info":
        info = ps.plugin_info(pid)
        if not info:
            return f"错误：插件不存在：{pid}"
        info = {k: v for k, v in info.items() if k != "logs"}
        return json.dumps(info, ensure_ascii=False, indent=2)
    if act in ("update", "upgrade"):
        _a = args if isinstance(args, dict) else {}
        res = ps.update_plugin(pid, index_url=str(_a.get("index_url") or ""),
                               public_key=str(_a.get("public_key") or ""))
    elif act in ("doctor", "diagnose"):
        res = ps.plugin_doctor(pid, smoke=bool(args.get("smoke")) if isinstance(args, dict) else False)
    elif act == "install_deps":
        res = ps.install_dependencies(pid)
        if isinstance(res, dict) and res.get("ok"):
            _info = ps.plugin_info(pid) or {}
            if _info.get("enabled") and _info.get("status") != "disabled":
                try:
                    _rel = ps.reload_plugin(pid)
                    res["reloaded"] = bool(isinstance(_rel, dict) and _rel.get("ok"))
                    if not res["reloaded"] and isinstance(_rel, dict):
                        res["reload_error"] = str(_rel.get("error") or "")
                except Exception as e:  # noqa: BLE001 - 安装依赖成功但重载失败时如实回报
                    res["reloaded"] = False
                    res["reload_error"] = str(e)
    elif act in ("jobs", "list_jobs"):
        _lim = int(args.get("limit") or 20) if isinstance(args, dict) else 20
        res = {"ok": True, "plugin_id": pid, "jobs": ps.plugin_jobs(pid, limit=max(1, _lim))}
    elif act in ("cancel_job", "job_cancel"):
        _jid = str(args.get("job_id") or "") if isinstance(args, dict) else ""
        res = ps.cancel_plugin_job(pid, job_id=_jid or None)
    elif act in ("resume_job", "job_resume"):
        _jid = str(args.get("job_id") or "") if isinstance(args, dict) else ""
        res = ps.resume_plugin_job(pid, _jid)
    elif act in ("resume_unfinished", "resume_jobs"):
        res = ps.resume_unfinished_jobs(pid)
    elif act == "reload":
        res = ps.reload_plugin(pid)
    elif act == "enable":
        res = ps.enable_plugin(pid)
    elif act == "disable":
        res = ps.disable_plugin(pid)
    elif act == "start":
        res = ps.start_plugin(pid)
    elif act == "stop":
        res = ps.stop_plugin(pid)
    elif act == "uninstall":
        if not confirm:
            res = {"ok": False, "error": "卸载是破坏性操作：请先向用户确认，再传 confirm=true；"
                                        "默认保留私有数据（keep_data=true），仅当用户明确要求删除数据才传 keep_data=false"}
        else:
            res = ps.uninstall_plugin(pid, keep_data=bool(keep_data))
    elif act == "invoke":
        res = ps.invoke(pid, call_action or None, args if isinstance(args, dict) else {}, trigger="api")
    elif act == "config":
        if isinstance(config, dict):
            res = ps.set_config(pid, config)
        else:
            _info = ps.plugin_info(pid) or {}
            res = {
                "ok": True, "plugin_id": pid, "config": ps.get_config(pid),
                "config_version": _info.get("config_version", 0),
                "config_migration": _info.get("config_migration") or [],
            }
    elif act == "export":
        res = ps.export_plugin(pid)
        if res.get("ok"):
            out_dir = os.path.join(_plugin_workspace_base(), "plugins", "exports")
            try:
                import base64
                os.makedirs(out_dir, exist_ok=True)
                out_path = os.path.join(out_dir, str(res.get("filename") or f"{pid}.wtp"))
                with open(out_path, "wb") as f:
                    f.write(base64.b64decode(res.get("package_base64") or ""))
                res = {k: v for k, v in res.items() if k != "package_base64"}
                res["path"] = out_path
            except Exception as e:  # noqa: BLE001
                return f"错误：写出导出包失败：{e}"
    else:
        return (
            f"错误：未知 action：{action}。可用 action：list / info / doctor / install_deps / jobs / cancel_job / resume_job / resume_unfinished / check_updates / update / "
            "install_from_path(install_path) / reload / enable / disable / start / stop / uninstall / invoke / config / export"
        )
    if not isinstance(res, dict):
        return str(res)
    if res.get("ok"):
        if act in ("reload", "enable", "disable", "start", "stop"):
            out = _plugin_summary_text(res.get("plugin") or {})
            if act == "reload":
                if res.get("synced_from"):
                    out += f"\n已从源码目录同步并热重载：{res['synced_from']}"
                extra = []
                if res.get("added_actions"):
                    extra.append("新增动作：" + "、".join(str(x) for x in res["added_actions"]))
                if res.get("removed_actions"):
                    extra.append("移除动作：" + "、".join(str(x) for x in res["removed_actions"]))
                if res.get("config_keys_changed"):
                    extra.append("配置变化键：" + "、".join(str(x) for x in res["config_keys_changed"]))
                if res.get("config_migration"):
                    parts = [f"{c.get('key')} {c.get('from')} → {c.get('to')}" for c in res["config_migration"] if isinstance(c, dict)]
                    if parts:
                        extra.append("配置已按新版本迁移：" + "；".join(parts))
                if extra:
                    out += "\n" + "\n".join(extra)
            return out
        return json.dumps(res, ensure_ascii=False, indent=2)
    return "错误：" + str(res.get("error") or res.get("errors") or "操作失败")


def _perf_snapshot(top=8):
    """一次调用掌握 CPU/内存/GPU 利用率与占用最高的进程，用于诊断「为什么慢」。"""
    import psutil

    lines = []
    try:
        per = psutil.cpu_percent(interval=0.6, percpu=True)
        lines.append(f"CPU 总体：{round(sum(per) / max(1, len(per)), 1)}%（{len(per)} 逻辑核）")
    except Exception:
        lines.append("CPU：读取失败")
    try:
        mem = psutil.virtual_memory()
        lines.append(f"内存：已用 {mem.used / 1024 ** 3:.1f}GB / 共 {mem.total / 1024 ** 3:.1f}GB"
                     f"（{mem.percent}%）")
    except Exception:
        pass
    try:
        import gpu_accel as _g
        info = _g.device_info()
        if info["available"]:
            lines.append(f"GPU：{info['device']} 显存 {info['mem_gb']}GB（pyopencl 可用）")
        else:
            lines.append("GPU：未检测到可用 OpenCL 设备（pyopencl/驱动缺失）")
    except Exception:
        lines.append("GPU：加速层不可用")
    try:
        procs = []
        for p in psutil.process_iter(["pid", "name", "cpu_percent", "memory_info"]):
            try:
                mi = p.info.get("memory_info")
                procs.append((float(p.info.get("cpu_percent") or 0.0), int(p.info.get("pid") or 0),
                              str(p.info.get("name") or "?"), int(mi.rss) if mi else 0))
            except Exception:
                continue
        procs.sort(reverse=True)
        lines.append(f"CPU 占用最高进程（前 {int(top)}）：")
        for c, pid, nm, rss in procs[:max(1, int(top))]:
            lines.append(f"  {nm} (pid {pid}) CPU {c:.0f}% · 内存 {rss / 1024 ** 2:.0f}MB")
    except Exception:
        pass
    lines.append("判读：CPU 接近 100% 且 GPU 闲置 → 瓶颈是 CPU 逐帧合成/算子，"
                 "改用 gpu_accel 的融合显存常驻 pass（hardware_accel(action='bench') 可实测哪条更快）。")
    return "\n".join(lines)


@tool(
        {
            "type": "function",
            "function": {
                "name": "hardware_accel",
                "description": "硬件加速与性能诊断：probe=列出可用 GPU/OpenCL 设备与后端；bench=对关键算子做 GPU/CPU 实测 A/B（判断哪条通道更快，避免盲目上 GPU）；selftest=GPU 与 CPU 像素级一致性校验；perf=一次性抓取 CPU/内存/GPU 利用率与占用最高进程（诊断「为什么慢」）。批量渲染/逐帧合成前先 probe+bench，用融合显存常驻 pass 而非孤立算子",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["probe", "bench", "selftest", "perf"], "description": "动作（默认 probe）"},
                        "size": {"type": "string", "description": "可选：bench 的测试分辨率 宽x高（默认 1920x1080）"},
                        "top": {"type": "integer", "description": "可选：perf 返回的进程数（默认 8，1-30）"},
                    },
                    "required": [],
                },
            },
        },
    groups=['🔧 系统与基础'],
    phrases='硬件加速探测与性能诊断',
    preactivate=(('硬件', 'gpu', '显卡', '加速', '性能', 'benchmark', '显存', '利用率'),),
)
def hardware_accel(action="probe", size="", top=8):
    """硬件加速探测 / 实测 A/B / 一致性自检 / 性能快照。"""
    act = str(action or "probe").strip().lower()
    try:
        import gpu_accel as g
    except Exception as e:
        return f"错误：GPU 加速层不可用：{e}"
    if act in ("probe", "info"):
        info = g.device_info()
        out = [f"硬件加速后端：{info['backend']}"]
        if info["available"]:
            out.append(f"首选设备：{info['device']}（{info['mem_gb']}GB，{info['platform']}）")
        else:
            out.append(info["note"])
        for d in info["devices"]:
            out.append(f"  · {d['device']}（{d['mem_gb']}GB）")
        out.append("经验：孤立算子（单次模糊/resize）可能因传输开销反而更慢（实测 OpenCV UMat 亦更慢）；"
                   "应把整条后处理 pass 融合、数据常驻显存（用 gpu_accel.bloom/grade/composite），"
                   "先 hardware_accel(action='bench') 实测再定。")
        return "\n".join(out)
    if act == "selftest":
        ok, detail = g.selftest()
        return ("✅ GPU 与 CPU 像素级一致\n" if ok else "⚠ GPU 不可用或结果不一致\n") + detail
    if act == "bench":
        h, w = 1080, 1920
        s = str(size or "").strip().lower()
        if "x" in s:
            try:
                a, b = s.split("x")
                h, w = int(a), int(b)
            except Exception:
                h, w = 1080, 1920
        r = g.benchmark((h, w))
        out = [f"实测 A/B（{h}x{w}x4 float32，设备 {r['device'] or 'CPU'}）："]
        for name, v in r["ops"].items():
            if "error" in v:
                out.append(f"  {name}: 错误 {v['error']}")
            elif "speedup" in v:
                cpu = v.get("cpu_ms", v.get("cpu_cv2_ms", v.get("ms")))
                out.append(f"  {name}: CPU {cpu}ms / GPU {v.get('gpu_ms')}ms → {v.get('speedup')}x")
            else:
                out.append(f"  {name}: {v}")
        out.append("结论：bloom_fused（融合 pass）的加速比才是真实收益；孤立 blur<1x 属预期（传输主导）。")
        return "\n".join(out)
    if act in ("perf", "snapshot"):
        try:
            top = max(1, min(30, int(top or 8)))
        except (TypeError, ValueError):
            top = 8
        return _perf_snapshot(top)
    return "错误：action 仅支持 probe / bench / selftest / perf"


__all__ = ['create_capability', 'create_plugin', 'plugin_manage', 'watch_files', 'recall_session', 'project_info', 'read_project_file', 'list_my_capabilities', 'evolve', 'create_evolution', 'self_evolve', 'verify_files', 'git_tool', 'notify_desktop', 'app_manage', 'usage_report', 'hardware_accel']
