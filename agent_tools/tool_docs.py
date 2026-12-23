"""tool_docs —— P0-1 批量拆分（工具域模块）：📊 数据与文档.

共享符号策略：permissions / security / shared / toolkit 为独立模块直接 import；
阈值常量/锁统一从 shared 导入（P1-3 下沉：见 shared.py「工具域阈值与锁」节）；
仅剩余辅助函数仍依赖主文件加载顺序契约（在 `from agent_tools import *` 前已定义）。
"""

import atexit
import json
import os
import queue
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import time

import deepseek_client as _dc  # 可变注入配置动态访问（dc.X 注入后立即生效）
import permissions
from db_utils import force_limit  # L3: SQL 层强制 LIMIT（防无界查询）
from db_utils import table_to_md as _md_table  # 统一 markdown 表格渲染（含 | 转义）
from deepseek_client import (
    _TABLE_CELL_MAX,
    _atomic_write,
    _db_conn,
    _db_execute_mysql,
    _db_execute_postgres,
    _db_execute_sqlite,
    _load_secrets,
    _md_inline_html,
    _md_table_rows,
    _parse_page_range,
    _read_optional_text,
    _readonly_stmt,
    _register_cjk_font,
    _save_secrets,
    _strip_html_tags,
    _table_to_md,
)
from shared import (  # D4: 参数校验辅助
    DOCX_MAX_DEFAULT,
    KV_VALUE_MAX_BYTES,
    PDF_EXTRACT_MAX_OUTPUT,
    PPTX_MAX_DEFAULT,
    PPTX_MAX_NOTES,
    PPTX_MAX_PAGE_BODY,
    TABLE_READ_MAX_ROWS,
    clamp_int,
    over_limit,
)
from toolkit import tool  # noqa: F401  # 装饰器 + 工具名 re-export

# L3: SQLite 只读查询语句级超时（progress handler 中断慢查询，防占住共享工具线程池）
_SQLITE_QUERY_TIMEOUT_S = 15.0


# ── MySQL / PostgreSQL 只读查询的公共部分 ────────────────────────────
# 两个工具此前是近乎逐行复制（相似度 0.88）：校验骨架、结果格式化、取值截断
# 完全一致，只有驱动、默认端口、超时参数不同。把它们收拢到此处，新增一种
# 数据库只需给出「连接参数」与「执行器」两个差异点。
def _truncate_cells(row):
    """把一行结果转成字符串并按单元格上限截断（三种数据库查询共用同一口径）。"""
    cells = [str(x) if x is not None else "" for x in row]
    if not (_TABLE_CELL_MAX and _TABLE_CELL_MAX > 0):
        return cells
    return [c[:_TABLE_CELL_MAX] + ("…" if len(c) > _TABLE_CELL_MAX else "") for c in cells]


def _format_query_rows(cols, rows, limit):
    """把结果集渲染成「表头 | 行」的纯文本（MySQL/PostgreSQL 共用，输出格式保持一致）。"""
    lines = [" | ".join(cols)] if cols else []
    for r in rows:
        lines.append(" | ".join(_truncate_cells(r)))
    extra = "" if len(rows) < limit else " [已截断]"
    return "\n".join(lines) + extra if lines else "执行成功（无结果集）"


def _readonly_query(kind, driver, connect, connection, sql, max_rows, setting_up=None):
    """MySQL/PostgreSQL 只读查询的共用执行体。

    kind        —— db_config.json 里的配置节名（mysql / postgres）
    driver      —— 导入语句用的模块名，仅用于提示安装
    connect     —— 用连接参数 dict 建立连接的工厂
    setting_up  —— 建连后、执行前的会话设置（可失败，失败不阻断，见下）
    """
    try:
        __import__(driver)
    except ImportError:
        return f"错误：需要 {driver}（pip install {driver}）"
    if not str(sql or "").strip():
        return "错误：sql 必填"
    cfg, err = _db_conn(kind, connection)
    if cfg is None:
        return err
    if not _readonly_stmt(sql):
        return "错误：仅允许只读查询（SELECT / SHOW / DESC）"
    limit = clamp_int(max_rows, 20, lo=1, hi=200)
    sql = force_limit(sql, limit)  # L3: SQL 层强制 LIMIT
    try:
        conn = connect(cfg)
        try:
            cur = conn.cursor()
            if setting_up is not None:
                # 会话级超时设置属于尽力而为：个别托管实例（或代理）不支持该
                # 变量时不应让整条只读查询失败——连接本身的 read_timeout /
                # statement_timeout 已提供兜底。
                try:
                    setting_up(cur)
                except Exception:  # silent-except: 会话级超时设置尽力而为，不支持也不影响查询（连接自带超时兜底）
                    pass
            cur.execute(str(sql))
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchmany(limit)
            return _format_query_rows(cols, rows, limit)
        finally:
            try:
                conn.close()
            except Exception:  # silent-except: 关闭连接失败无补救手段，且不影响已取回的结果
                pass
    except Exception as e:
        return f"错误：{kind} 查询失败: {e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "database_query_mysql",
                "description": "MySQL 只读查询（SELECT/SHOW/DESC）。连接在数据目录 db_config.json 的 mysql.<connection> 配置",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "connection": {"type": "string", "description": "可选：连接名（默认 default）"},
                        "sql": {"type": "string", "description": "只读 SQL 语句"},
                        "max_rows": {"type": "integer", "description": "可选：最多返回行数（默认 20）"},
                    },
                    "required": ["sql"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='MySQL 只读查询',
    preactivate=(('数据库', 'sql', 'mysql', 'postgres'),),
)
def database_query_mysql(connection="default", sql="", max_rows=20):
    """MySQL 只读查询（SELECT/SHOW/DESC；连接在 db_config.json 配置）。"""
    def _connect(cfg):
        import pymysql
        return pymysql.connect(
            host=str(cfg.get("host") or "127.0.0.1"),
            port=int(cfg.get("port") or 3306),
            user=str(cfg.get("user") or ""),
            password=str(cfg.get("password") or ""),
            database=str(cfg.get("database") or ""),
            charset="utf8mb4", connect_timeout=5, read_timeout=15,
        )

    return _readonly_query(
        "mysql", "pymysql", _connect, connection, sql, max_rows,
        setting_up=lambda cur: cur.execute("SET SESSION max_execution_time=15000"),
    )


@tool(
        {
            "type": "function",
            "function": {
                "name": "database_query_postgres",
                "description": "PostgreSQL 只读查询（SELECT/SHOW/DESC）。连接在数据目录 db_config.json 的 postgres.<connection> 配置",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "connection": {"type": "string", "description": "可选：连接名（默认 default）"},
                        "sql": {"type": "string", "description": "只读 SQL 语句"},
                        "max_rows": {"type": "integer", "description": "可选：最多返回行数（默认 20）"},
                    },
                    "required": ["sql"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='PostgreSQL 只读查询',
    preactivate=(('数据库', 'sql', 'mysql', 'postgres'),),
)
def database_query_postgres(connection="default", sql="", max_rows=20):
    """PostgreSQL 只读查询（SELECT/SHOW/DESC；连接在 db_config.json 配置）。"""
    def _connect(cfg):
        import psycopg2
        return psycopg2.connect(
            host=str(cfg.get("host") or "127.0.0.1"),
            port=int(cfg.get("port") or 5432),
            user=str(cfg.get("user") or ""),
            password=str(cfg.get("password") or ""),
            dbname=str(cfg.get("database") or ""),
            connect_timeout=5,
            # 语句超时：只读查询最长 15 秒，防慢查询占住共享工具线程池
            options="-c statement_timeout=15000",
        )

    return _readonly_query("postgres", "psycopg2", _connect, connection, sql, max_rows)


@tool(
        {
            "type": "function",
            "function": {
                "name": "read_excel",
                "description": "读取 Excel 文件（.xlsx，openpyxl），返回 markdown 表格（首行默认作表头，has_header=false 时补占位表头）；公式列读到缓存值，若为空会给出提示",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Excel 文件绝对路径"},
                        "sheet": {"type": "string", "description": "可选：工作表名或序号（默认第一个）"},
                        "max_rows": {"type": "integer", "description": "可选：最多返回行数（默认 100）"},
                        "has_header": {"type": "boolean", "description": "可选：首行是否为表头（默认 true；false 时补占位列名 col_1..col_n）"},
                    },
                    "required": ["path"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='读 Excel',
    preactivate=(('表格', 'excel', 'csv', '报表'),),
)
def read_excel(path, sheet=0, max_rows=100, has_header=True):
    """读取 Excel 文件（openpyxl，.xlsx）。返回 markdown 表格；首行默认作表头。"""
    try:
        from openpyxl import load_workbook
    except ImportError:
        return "错误：需要 openpyxl（pip install openpyxl）"
    if not path or not str(path).strip():
        return "错误：path 必填"
    p = permissions.resolve(path)
    if not p or not os.path.isfile(p):
        return f"错误：文件不存在：{p}"
    ok, reason = permissions.check_filesystem(p, write=False)
    if not ok:
        return reason
    try:
        _hi = TABLE_READ_MAX_ROWS if (TABLE_READ_MAX_ROWS and TABLE_READ_MAX_ROWS > 0) else None
        limit = clamp_int(max_rows, 100, lo=1, hi=_hi)
    except (TypeError, ValueError):
        limit = 100
    try:
        wb = load_workbook(p, read_only=True, data_only=True)
        try:
            if isinstance(sheet, int) or (isinstance(sheet, str) and sheet.strip().isdigit()):
                # 兼容 JSON 数字字符串序号（schema 声明为 string，'0'/'1' 此前会 KeyError）
                idx = int(sheet)
                ws = wb.worksheets[min(idx, len(wb.worksheets) - 1)] if wb.worksheets else wb.active
            else:
                ws = wb[sheet]
        except KeyError:
            return f"错误：工作表不存在：{sheet}"
        grid = []
        for i, row in enumerate(ws.iter_rows(values_only=True)):
            if i >= limit:
                break
            grid.append([("" if v is None else v) for v in row])
        if not grid:
            return "（空工作表）"
        # 公式无缓存值探测：data_only=True 只能读缓存，程序新写 / 未用 Excel 打开过的
        # 公式单元格值为 None——单独开 data_only=False 检查是否"疑似公式"（值以 = 开头）。
        formula_hit = None
        try:
            if any(v is None or (isinstance(v, str) and not v) for row in grid for v in row):
                wb_f = load_workbook(p, data_only=False)
                ws_f = wb_f[wb_f.sheetnames[wb.sheetnames.index(ws.title)]] if ws.title in wb_f.sheetnames else wb_f.active
                for row in ws_f.iter_rows(min_row=1, max_row=len(grid), max_col=max((len(r) for r in grid), default=1)):
                    for cell in row:
                        if isinstance(cell.value, str) and cell.value.lstrip().startswith("="):
                            formula_hit = cell.coordinate
                            break
                    if formula_hit:
                        break
        except Exception:
            pass
        # 归一化：全为字符串/数字，交给 _md_table 统一截断 + 转义
        body = [[("" if c is None else str(c)) for c in row] for row in grid]
        if not bool(has_header):
            ncols = max(len(r) for r in body) if body else 1
            header = [f"col_{i}" for i in range(1, ncols + 1)]
            data_rows = body
        else:
            header, data_rows = body[0], body[1:]
        md = _md_table([header] + data_rows) if data_rows else _md_table([header])
        note = ""
        if len(grid) >= limit:
            note += f"[前 {limit} 行…]"
        if formula_hit is not None:
            note += f"\n[提示: {formula_hit} 含公式，当前读到的是缓存值/为空；请先用 Excel 打开保存或指定 data_only=False]"
        return f"{md}\n[共 {len(grid)} 行{note}]"
    except Exception as e:
        return f"错误：读取 Excel 失败: {e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "epub_read",
                "description": "读取 EPUB 电子书正文为纯文本（依赖 ebooklib，缺失时返回安装指引）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "EPUB 文件绝对路径"},
                        "max_chars": {"type": "integer", "description": "可选：最多返回字符数（默认 20000）"},
                    },
                    "required": ["path"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='读取 epub 电子书',
    preactivate=(('电子书', 'epub', 'mobi', 'kindle'),),
)
def epub_read(path, max_chars=20000):
    """读取 EPUB 电子书正文为纯文本（依赖 ebooklib，缺失时返回安装指引）。"""
    p_or_err = _read_optional_text(path, max_chars)
    if p_or_err[0] is None:
        return p_or_err[1]
    p, limit = p_or_err
    try:
        import ebooklib
        from ebooklib import epub
    except ImportError:
        return "错误：需要 ebooklib（pip install ebooklib）"
    try:
        book = epub.read_epub(p)
        parts = []
        for item in book.get_items_of_type(ebooklib.ITEM_DOCUMENT):
            body = item.get_body_content() or b""
            parts.append(_strip_html_tags(body.decode("utf-8", errors="replace")))
        text = "\n\n".join(x for x in parts if x)
        if not text:
            return "（EPUB 无正文内容）"
        if len(text) > limit:
            text = text[:limit] + f"\n[正文已截断前 {limit} 字符]"
        return text
    except Exception as e:
        return f"错误：读取 EPUB 失败: {e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "mobi_read",
                "description": "读取 MOBI 电子书正文为纯文本（依赖 mobi 库，缺失时返回安装指引）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "MOBI 文件绝对路径"},
                        "max_chars": {"type": "integer", "description": "可选：最多返回字符数（默认 20000）"},
                    },
                    "required": ["path"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='读取 mobi 电子书',
    preactivate=(('电子书', 'epub', 'mobi', 'kindle'),),
)
def mobi_read(path, max_chars=20000):
    """读取 MOBI 电子书正文为纯文本（依赖 mobi 库，缺失时返回安装指引）。"""
    p_or_err = _read_optional_text(path, max_chars)
    if p_or_err[0] is None:
        return p_or_err[1]
    p, limit = p_or_err
    try:
        import mobi as _mobi
    except ImportError:
        return "错误：需要 mobi（pip install mobi）"
    try:
        text = ""
        # 兼容不同 mobi 实现的 API：mobi.Mobi（iscc 版）/ mobi.extract（0.4.x，无 Mobi 类）
        if hasattr(_mobi, "Mobi"):
            book = _mobi.Mobi(p)
            book.parse()
            text = str(book) if hasattr(book, "__str__") else ""
            if not text:
                text = "\n\n".join(str(getattr(book, field, "")) for field in ("title", "author", "publisher", "description"))
        elif hasattr(_mobi, "extract"):
            res = _mobi.extract(p)
            if isinstance(res, tuple) and len(res) >= 2:
                try:
                    with open(res[1], encoding="utf-8", errors="replace") as f:
                        text = f.read()
                except Exception:
                    text = ""
            elif isinstance(res, (bytes, bytearray)):
                text = res.decode("utf-8", "replace")
            elif isinstance(res, str):
                text = res
        else:
            return "错误：当前 mobi 库无可用的解析接口，建议转 EPUB 后用 epub_read"
        if len(text) > limit:
            text = text[:limit] + f"\n[正文已截断前 {limit} 字符]"
        return text or "（MOBI 解析无文本，可先转 EPUB 再读）"
    except Exception as e:
        return f"错误：读取 MOBI 失败: {e}"


# ── S15: 文档解析增强（.doc 原生 piece table / 域代码剥离 / 结构索引 / XML 清洗）──
_XML_ILLEGAL_RE = re.compile(
    r"[^\u0009\u000a\u000d\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]"
)
_WORD_FIELD_NOISE_RE = re.compile(
    r"\b(?:HYPERLINK|PAGEREF|TOC|REF|SEQ|PAGE|NUMPAGES|MERGEFIELD|FORMTEXT|EMBED)"
    r"\s+(?:\\[a-zA-Z*]\s*)?(?:\"[^\"]*\"|_Toc[^\s\r\n\x07]*|[^\r\n\x07]{1,120}?\\[a-zA-Z*])"
    r"[^\r\n\x07]{0,160}",
    re.I,
)
_DOC_HEADING_RE = re.compile(
    r"^(?:第[一二三四五六七八九十百千0-9]+[章节部分篇]|[一二三四五六七八九十]+[、.．]|"
    r"[（(][一二三四五六七八九十0-9]+[）)]|[0-9]+(?:\.[0-9]+){0,3}[、.．\s])"
)


def _sanitize_xml_text(value):
    """清理 XML 1.0 非法字符（python-docx/lxml 写入时遇到控制字符会抛 ValueError）。"""
    s = "" if value is None else str(value)
    s = s.replace("\x0b", "\n").replace("\x0c", "\n")
    return _XML_ILLEGAL_RE.sub("", s)


def _store_long_text(name, text):
    """把长文本落盘到工作区 long_results，返回路径（失败返回空串，不影响主结果）。"""
    try:
        ws = str((getattr(permissions, "WORKSPACE_DIR", "") or _dc.WORKING_DIR or "")).strip()
        if not ws:
            return ""
        os.makedirs(os.path.join(ws, "long_results"), exist_ok=True)
        safe = re.sub(r"[^\w.\-]+", "_", str(name or "result"))[:40] or "result"
        fn = f"{safe}_{int(time.time() * 1000)}_{os.getpid()}.txt"
        path = os.path.join(ws, "long_results", fn)
        with open(path, "w", encoding="utf-8", errors="replace") as f:
            f.write(str(text))
        return path
    except Exception:
        return ""


def _slice_long_text(text, offset=0, limit=0, name="text"):
    """返回 [offset, offset+limit) 切片；截断时附 next_offset + 全文存盘路径。"""
    body = str(text or "")
    try:
        start = max(0, int(offset or 0))
    except (TypeError, ValueError):
        start = 0
    try:
        lim = int(limit or 0)
    except (TypeError, ValueError):
        lim = 0
    if start > len(body):
        start = len(body)
    chunk = body[start:start + lim] if lim > 0 else body[start:]
    end = start + len(chunk)
    if start > 0:
        chunk = f"[续读：第 {start}-{end} 字符 / 共 {len(body)} 字符]\n" + chunk
    if end < len(body):
        saved = _store_long_text(name, body)
        hint = (
            f"\n[内容较长已截断：共 {len(body)} 字符，已返回 {start}-{end}；"
            f"next_offset={end}"
        )
        if saved:
            hint += f"；全文已存盘：{saved}（可用 read_file 按行分段读取）"
        hint += "]"
        chunk += hint
    return chunk


def _decode_doc_piece(raw, unicode_piece=False):
    """piece 字节解码：Unicode 片段 UTF-16LE；压缩片段嗅探 UTF-8 → GB18030 → CP1252。"""
    if unicode_piece:
        return raw.decode("utf-16-le", errors="replace"), "utf-16-le"
    for enc in ("utf-8", "gb18030", "cp1252", "latin-1"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace"), "latin-1"


def _fib_fc_lcb(word, index=33):
    """从 Word 97-2003 FIB 的 FibRgFcLcb 取出第 index 对 (fc,lcb)。"""
    pos = 0x20
    if len(word) < pos + 4:
        raise ValueError("WordDocument 流过短")
    csw = struct.unpack_from("<H", word, pos)[0]
    pos += 2 + csw * 2
    cslw = struct.unpack_from("<H", word, pos)[0]
    pos += 2 + cslw * 4
    cb = struct.unpack_from("<H", word, pos)[0]
    pos += 2
    if not cb or index >= cb:
        raise ValueError("FIB 缺少 piece table 索引")
    fc, lcb = struct.unpack_from("<II", word, pos + index * 8)
    return int(fc), int(lcb)


def _parse_doc_clx(word, table, fc_clx, lcb_clx):
    """解析 CLX 的 Pcdt → [(cp_start, cp_end, fc_raw)] 与 piece 原始流。"""
    if lcb_clx <= 0 or fc_clx < 0 or fc_clx + lcb_clx > len(table):
        raise ValueError("CLX 偏移越界")
    clx = table[fc_clx:fc_clx + lcb_clx]
    pos = 0
    plc = b""
    while pos < len(clx):
        kind = clx[pos]
        if kind == 1:
            if pos + 3 > len(clx):
                break
            cb = struct.unpack_from("<H", clx, pos + 1)[0]
            pos += 3 + cb
        elif kind == 2:
            if pos + 5 > len(clx):
                break
            lcb = struct.unpack_from("<I", clx, pos + 1)[0]
            plc = clx[pos + 5:pos + 5 + lcb]
            break
        else:
            break
    if len(plc) < 16:
        raise ValueError("PLCPCD 为空或损坏")
    n = (len(plc) - 4) // 12
    if n <= 0 or len(plc) < 12 * n + 4:
        raise ValueError("PLCPCD 片段数非法")
    cps = struct.unpack_from(f"<{n + 1}I", plc, 0)
    out = []
    pcd_base = 4 * (n + 1)
    for i in range(n):
        cells = int(cps[i + 1]) - int(cps[i])
        if cells <= 0:
            continue
        fc_raw = struct.unpack_from("<I", plc, pcd_base + i * 8 + 2)[0]
        out.append((int(cps[i]), int(cps[i + 1]), fc_raw))
    if not out:
        raise ValueError("PLCPCD 无可读片段")
    return out


def _read_doc_piece_text(path):
    """用 olefile 读取 Word 97-2003 .doc 的 piece table，返回 (原文, 编码列表)。"""
    import olefile
    with olefile.OleFileIO(path) as ole:
        if not ole.exists("WordDocument"):
            raise ValueError("不是有效的 .doc（缺少 WordDocument 流）")
        word = ole.openstream("WordDocument").read()
        flags = struct.unpack_from("<H", word, 0x0A)[0] if len(word) > 0x0C else 0
        tbl = "1Table" if (flags & 0x0200) else "0Table"
        if not ole.exists(tbl):
            tbl = "1Table" if ole.exists("1Table") else ("0Table" if ole.exists("0Table") else "")
        if not tbl:
            raise ValueError("缺少 0Table/1Table 流")
        table = ole.openstream(tbl).read()
    fc_clx, lcb_clx = _fib_fc_lcb(word, 33)
    pieces = _parse_doc_clx(word, table, fc_clx, lcb_clx)
    chunks = []
    encs = []
    for _cp0, _cp1, fc_raw in pieces:
        cp_len = _cp1 - _cp0
        if fc_raw & 0x40000000:
            fc = (fc_raw & 0x3FFFFFFF) // 2
            raw = word[fc:fc + cp_len]
            txt, enc = _decode_doc_piece(raw, False)
        else:
            fc = fc_raw & 0x3FFFFFFF
            raw = word[fc:fc + cp_len * 2]
            txt, enc = _decode_doc_piece(raw, True)
        if enc not in encs:
            encs.append(enc)
        chunks.append(txt)
    return "".join(chunks), encs


def _strip_word_fields(text):
    """剥离 Word 域代码（\\x13 指令 \\x14 结果 \\x15）：保留结果文本，丢弃指令与残留噪音。"""
    s = str(text or "")
    out = []
    stack = []
    for ch in s:
        if ch == "\x13":
            stack.append("code")
        elif ch == "\x14":
            if stack:
                stack[-1] = "result"
        elif ch == "\x15":
            if stack:
                stack.pop()
        else:
            if not any(st == "code" for st in stack):
                out.append(ch)
    cleaned = "".join(out)
    cleaned = _WORD_FIELD_NOISE_RE.sub("", cleaned)
    return cleaned


def _doc_clean_para(s):
    """清理段落/单元格文本中的控制符；\\r 保留为段内换行。"""
    s = str(s or "")
    s = s.replace("\x0b", "\n").replace("\x1e", "-").replace("\x1f", "")
    s = "".join(ch for ch in s if ch in ("\n", "\t") or ord(ch) >= 32)
    lines = []
    for ln in re.split(r"\r\n?|\n", s):
        t = ln.replace("\xa0", " ").strip()
        if t:
            lines.append(t)
    return "\n".join(lines).strip()


def _parse_doc_table(text, mark_pos, first_cell):
    """从首个 \x07 起解析一张 Word 表格；按首行列数对齐后续行（空单元格不误判行结束）。

    Word 二进制：单元格结束 \x07，行结束再多一个 \x07（末尾连续三个 \x07 表示最后
    一格为空）。首行推断列数 N，后续每行固定取 N 格再吃一个行结束标记。
    返回 (rows, next_pos)；不像合法表格返回 (None, mark_pos + 1)。
    """
    n = len(text)
    cells = [_doc_clean_para(first_cell)]
    j = mark_pos + 1  # 跳过首格结束标记
    # 扫描首行：直到遇到连续两个 \x07（当前格 + 行结束）或发现分页符
    while j < n:
        if text[j] == "\x07":
            j += 1
            break
        k = text.find("\x07", j)
        if k == -1:
            return None, mark_pos + 1
        seg = text[j:k]
        if "\x0c" in seg:
            return None, mark_pos + 1
        cells.append(_doc_clean_para(seg))
        j = k + 1
    else:
        return None, mark_pos + 1
    # 首行若只有一个空单元格/无内容，不视为表格
    if not cells or not any(c.strip() for c in cells):
        return None, mark_pos + 1
    if len(cells) == 1 and not cells[0].strip():
        return None, mark_pos + 1
    ncols = len(cells)
    rows = [cells]
    # 后续行：固定列数 + 一个行结束 \x07
    while j < n:
        save = j
        pos = j
        row = []
        ok = True
        for c in range(ncols):
            k = text.find("\x07", pos)
            if k == -1:
                ok = False
                break
            seg = text[pos:k]
            if "\x0c" in seg:
                ok = False
                break
            # 表后正文误当首格：首格通常是短字段名（允许少量单元格内换行）
            if c == 0 and (len(seg) > 1000 or seg.count("\r") > 8):
                ok = False
                break
            row.append(_doc_clean_para(seg))
            pos = k + 1
        if not ok or pos >= n or text[pos] != "\x07":
            j = save
            break
        j = pos + 1  # 跳过行结束标记
        rows.append(row)
    return rows, j


def _doc_text_to_blocks(text):
    """把 .doc piece 文本解析为有序段落/表格块：\\x07=单元格，\\x07\\x07=行结束，\\r=换行。"""
    text = str(text or "")
    # Word 常见变体：行结束标记被段落符隔开（\x07\r\x07 / \x07\n\x07）→ 去掉中间换行
    text = re.sub(r"\x07[ \t]*\r?\n?[ \t]*\x07", "\x07\x07", text)
    text = text.replace("\x0b", "\n")
    blocks = []
    buf = []

    def flush_para():
        nonlocal buf
        content = "".join(buf)
        buf = []
        for part in re.split(r"\r+", content):
            t = _doc_clean_para(part)
            if t:
                blocks.append(("p", t))

    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\x07":
            first = "".join(buf)
            buf = []
            rows, nxt = _parse_doc_table(text, i, first)
            if rows:
                blocks.append(("table", rows))
                i = nxt
                continue
            # 非表格的孤立 \x07：保留其前文本，标记本身忽略
            i = max(nxt, i + 1)
            continue
        if ch in ("\r", "\x0c"):
            flush_para()
            i += 1
            continue
        buf.append(ch)
        i += 1
    flush_para()
    return blocks


def _doc_blocks_to_text(blocks):
    parts = []
    for kind, val in blocks:
        if kind == "p":
            parts.append(val)
        elif kind == "table":
            parts.append(_table_to_md(val))
    return "\n\n".join(p for p in parts if p)


def _parse_doc_blocks(path):
    """读取 .doc：优先 olefile 原生解析；失败/缺库时尝试 antiword/catdoc。"""
    errors = []
    try:
        raw, encs = _read_doc_piece_text(path)
        cleaned = _strip_word_fields(raw)
        blocks = _doc_text_to_blocks(cleaned)
        if blocks:
            return blocks, encs
        errors.append("原生解析无正文")
    except ImportError:
        errors.append("未安装 olefile")
    except Exception as e:
        errors.append(f"原生解析失败: {e}")
    for exe in ("antiword", "catdoc"):
        if shutil.which(exe):
            try:
                proc = subprocess.run(
                    [exe, path], capture_output=True, text=True, timeout=30,
                    errors="replace",
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
                text = _strip_word_fields((proc.stdout or "").strip())
                if text:
                    return _doc_text_to_blocks(text), [exe]
                errors.append(f"{exe} 无输出")
            except Exception as e:
                errors.append(f"{exe} 失败: {e}")
    raise RuntimeError("；".join(errors) or "无法读取 .doc")


def _doc_heading_level(text):
    t = str(text or "").strip()
    if re.match(r"^第[一二三四五六七八九十百千0-9]+[章篇部分]", t):
        return 1
    if re.match(r"^第[一二三四五六七八九十百千0-9]+节", t):
        return 2
    m = re.match(r"^([0-9]+(?:\.[0-9]+){0,3})[、.．\s]", t)
    if m:
        return min(6, m.group(1).count(".") + 1)
    if re.match(r"^[一二三四五六七八九十]+[、.．]", t):
        return 1
    if re.match(r"^[（(][一二三四五六七八九十0-9]+[）)]", t):
        return 2
    return 0


def _looks_doc_heading(text):
    t = str(text or "").strip()
    if not t or "\n" in t or len(t) > 60:
        return False
    if t.endswith(("。", "；", ";", "，", ",")):
        return False
    if _DOC_HEADING_RE.match(t):
        return True
    return bool(re.match(r"^[A-Z][A-Z0-9 _\-/&]{3,40}$", t))


def _outline_from_sections(sections):
    out = []
    for s in sections:
        if s.get("level") == 0 and not (s.get("chars") or s.get("tables") or s.get("paragraphs")):
            continue
        out.append({
            "level": int(s.get("level") or 0),
            "title": str(s.get("title") or ""),
            "chars": int(s.get("chars") or 0),
            "tables": int(s.get("tables") or 0),
            "table_headers": list(s.get("table_headers") or []),
            "paragraphs": int(s.get("paragraphs") or 0),
            "images": int(s.get("images") or 0),
        })
    return out


def _nest_outline(items):
    roots = []
    stack = []
    for it in items:
        node = dict(it)
        node["children"] = []
        while stack and int(stack[-1].get("level") or 0) >= int(node.get("level") or 0):
            stack.pop()
        if stack:
            stack[-1]["children"].append(node)
        else:
            roots.append(node)
        stack.append(node)
    return roots


def _new_section(level, title):
    return {
        "level": int(level), "title": str(title or ""), "chars": 0,
        "tables": 0, "table_headers": [], "paragraphs": 0, "images": 0,
    }


def _extract_docx_data(path):
    """解析 .docx 为结构数据：正文 Markdown / 分节统计 / 表格 / 图片数。"""
    from docx import Document
    from docx.oxml.ns import qn
    from docx.table import Table as _Table
    from docx.text.paragraph import Paragraph as _Para

    doc = Document(path)
    sections = [_new_section(0, "(正文开头)")]
    cur = sections[0]
    parts = []
    tables = []
    img_total = 0
    para_total = 0
    for child in doc.element.body.iterchildren():
        tag = child.tag.split("}")[-1]
        if tag == "p":
            para = _Para(child, doc)
            text = (para.text or "").strip()
            drawings = child.findall(".//" + qn("w:drawing"))
            if drawings:
                n = len(drawings)
                img_total += n
                cur["images"] += n
            if not text:
                continue
            para_total += 1
            style = str(para.style.name or "")
            sl = style.lower()
            level = 0
            md_text = text
            if sl.startswith("title"):
                level = 1
                md_text = "# " + text
            elif sl.startswith("heading"):
                m = re.search(r"(\d+)\s*$", style)
                level = int(m.group(1)) if m else 1
                level = max(1, min(level, 6))
                md_text = "#" * level + " " + text
            elif "list bullet" in sl:
                md_text = "- " + text
            elif "list number" in sl:
                md_text = "1. " + text
            if level:
                cur = _new_section(level, text)
                sections.append(cur)
            else:
                cur["paragraphs"] += 1
            cur["chars"] += len(text)
            parts.append(md_text)
        elif tag == "tbl":
            table = _Table(child, doc)
            rows = [[_sanitize_xml_text(c.text).strip() for c in r.cells] for r in table.rows]
            rows = [r for r in rows if any(c for c in r)]
            if not rows:
                continue
            cur["tables"] += 1
            cur["chars"] += sum(len(c) for r in rows for c in r)
            header = rows[0]
            cur["table_headers"].append(header)
            tables.append({"section": cur["title"], "header": header, "rows": rows})
            parts.append(_table_to_md(rows))
    text = "\n\n".join(parts)
    if img_total:
        text += f"\n\n[图片: 共 {img_total} 张（占位标注，未提取图片本身）]"
    return {
        "text": text, "sections": sections, "tables": tables,
        "images": img_total, "paragraphs": para_total,
        "tables_count": len(tables),
    }


def _extract_doc_blocks_data(blocks, encs):
    sections = [_new_section(0, "(正文开头)")]
    cur = sections[0]
    parts = []
    tables = []
    for kind, val in blocks:
        if kind == "p":
            if _looks_doc_heading(val):
                level = _doc_heading_level(val) or 1
                cur = _new_section(level, val)
                sections.append(cur)
                parts.append("#" * min(level, 6) + " " + val)
            else:
                cur["paragraphs"] += 1
                cur["chars"] += len(val)
                parts.append(val)
        elif kind == "table":
            rows = val
            cur["tables"] += 1
            cur["chars"] += sum(len(c) for r in rows for c in r)
            header = rows[0] if rows else []
            cur["table_headers"].append(header)
            tables.append({"section": cur["title"], "header": header, "rows": rows})
            parts.append(_table_to_md(rows))
    return {
        "text": "\n\n".join(p for p in parts if p),
        "sections": sections, "tables": tables,
        "images": 0, "paragraphs": sum(1 for b in blocks if b[0] == "p"),
        "tables_count": len(tables), "encodings": encs,
    }


def _docx_check_data(path):
    from docx import Document
    from docx.oxml.ns import qn

    doc = Document(path)
    paras = list(doc.paragraphs)
    tables = list(doc.tables)
    headings = sum(
        1 for p in paras
        if str(p.style.name or "").lower().startswith(("heading", "title"))
    )
    chars = sum(len(p.text or "") for p in paras)
    for t in tables:
        for row in t.rows:
            for cell in row.cells:
                chars += len(cell.text or "")
    images = len(doc.element.body.findall(".//" + qn("w:drawing")))
    return {
        "ok": True,
        "paragraphs": len(paras),
        "tables": len(tables),
        "headings": headings,
        "chars": chars,
        "images": images,
        "sections": len(doc.sections),
        "readable": True,
    }


def _docx_check_summary(path):
    try:
        d = _docx_check_data(path)
        return (
            f"段落 {d['paragraphs']} · 表格 {d['tables']} · 标题 {d['headings']} · "
            f"字数 {d['chars']} · 图片 {d['images']} · 可读回 是"
        )
    except Exception:
        return "验收失败（文件可能无法打开）"


@tool(
        {
            "type": "function",
            "function": {
                "name": "doc_read",
                "description": "读取旧版 .doc 二进制文档正文：内建 olefile piece table 原生解析（剥离 HYPERLINK/PAGEREF 域代码、编码嗅探、表格转 Markdown）；缺 olefile 或非标准文档才回退 antiword/catdoc。勿用 aspose（评估版截断）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": ".doc 文件绝对路径"},
                        "max_chars": {"type": "integer", "description": "可选：最多返回字符数（默认 20000）"},
                        "offset": {"type": "integer", "description": "可选：起始字符偏移（默认 0；截断后按 next_offset 续读）"},
                    },
                    "required": ["path"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='读取 doc/rtf 等旧格式',
    preactivate=(('outlook', 'msg邮件', 'msg文件', '旧版doc', 'rtf'),),
)
def doc_read(path, max_chars=20000, offset=0):
    """读取旧版 .doc 二进制文档（olefile 原生 piece table，回退 antiword/catdoc）。"""
    p_or_err = _read_optional_text(path, max_chars)
    if p_or_err[0] is None:
        return p_or_err[1]
    p, limit = p_or_err
    try:
        blocks, _encs = _parse_doc_blocks(p)
        text = _doc_blocks_to_text(blocks)
    except Exception as e:
        return (
            f"错误：读取 .doc 失败：{e}。"
            "建议 pip_install olefile（原生解析）；Windows 也可安装 antiword/catdoc 或先用 Word 另存为 .docx。"
            "注意不要安装 aspose-words（评估版会截断正文）。"
        )
    if not text.strip():
        return "（文档无可见文本）"
    return _slice_long_text(text, offset=offset, limit=limit, name=os.path.basename(p))


@tool(
        {
            "type": "function",
            "function": {
                "name": "doc_extract",
                "description": "统一提取 .doc/.docx 结构为 JSON：outline 标题/每节字数表格数表头、tables 表格（表头+行数组）、text 正文；自动域代码剥离/编码嗅探/XML 非法字符清洗，超长带 next_offset 与全文存盘路径；不依赖 antiword/aspose",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": ".doc 或 .docx 文件绝对路径"},
                        "tables": {"type": "boolean", "description": "可选：是否返回 tables（默认 true）"},
                        "include_text": {"type": "boolean", "description": "可选：是否返回正文 text（默认 true）"},
                        "offset": {"type": "integer", "description": "可选：正文起始字符偏移（默认 0）"},
                        "max_chars": {"type": "integer", "description": "可选：正文最多返回字符数（默认 20000）"},
                    },
                    "required": ["path"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='提取文档结构与表格（doc/docx）',
    preactivate=(('word', 'docx', '旧版doc', '读取文档', '提取表格', '字段表'),),
)
def doc_extract(path, tables=True, include_text=True, offset=0, max_chars=20000):
    """统一提取 .doc/.docx：标题结构 + 表格 + 正文 JSON（带游标续读与全文落盘）。"""
    if not str(path or "").strip():
        return "错误：path 必填"
    ok, reason = permissions.check_filesystem(path, write=False)
    if not ok:
        return reason
    p = permissions.resolve(path)
    if not p or not os.path.isfile(p):
        return f"错误：文件不存在：{path}"
    ext = os.path.splitext(p)[1].lower()
    try:
        if ext == ".docx":
            data = _extract_docx_data(p)
            fmt, encs = "docx", ["zip/xml"]
        elif ext == ".doc":
            blocks, encs = _parse_doc_blocks(p)
            data = _extract_doc_blocks_data(blocks, encs)
            fmt = "doc"
        else:
            return "错误：doc_extract 仅支持 .doc / .docx（其他格式用 read_file / pdf_extract / read_excel）"
    except ImportError as e:
        pkg = "olefile" if ext == ".doc" else "python-docx"
        return f"错误：缺少 {pkg}（请 pip_install {pkg}；勿装 aspose-words 评估版会截断）：{e}"
    except Exception as e:
        return f"错误：文档提取失败：{e}"
    outline = _outline_from_sections(data.get("sections") or [])
    body = data.get("text") or ""
    try:
        start = max(0, min(int(offset or 0), len(body)))
    except (TypeError, ValueError):
        start = 0
    try:
        limit = int(max_chars or 20000)
    except (TypeError, ValueError):
        limit = 20000
    if limit <= 0:
        limit = 20000
    if include_text:
        chunk = body[start:start + limit]
        end = start + len(chunk)
    else:
        chunk, end = "", 0
    truncated = bool(include_text and end < len(body))
    result = {
        "path": p,
        "format": fmt,
        "encoding": ",".join(encs),
        "outline": outline,
        "tables": data.get("tables") if tables else [],
        "text": chunk if include_text else "",
        "total_chars": len(body),
        "offset": start if include_text else 0,
        "next_offset": end if truncated else None,
        "truncated": truncated,
        "paragraphs": data.get("paragraphs", 0),
        "images": data.get("images", 0),
    }
    if truncated:
        full_payload = dict(result)
        full_payload["text"] = body
        full_payload["truncated"] = False
        full_payload["next_offset"] = None
        saved = _store_long_text(
            os.path.basename(p) + ".extract.json",
            json.dumps(full_payload, ensure_ascii=False),
        )
        if saved:
            result["saved_to"] = saved
    return json.dumps(result, ensure_ascii=False)


@tool(
        {
            "type": "function",
            "function": {
                "name": "doc_tables",
                "description": "提取 .doc/.docx 全部表格为 JSON 二维数组（tables: [ [ [单元格...], ... ], ... ]），字段/类型/长度/空值/备注类表格直接读取，不用正则猜",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": ".doc 或 .docx 文件绝对路径"},
                    },
                    "required": ["path"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='提取 doc/docx 表格为数组',
    preactivate=(('word', 'docx', '旧版doc', '读取文档', '提取表格', '字段表'),),
)
def doc_tables(path):
    """提取 .doc/.docx 全部表格为 JSON 二维数组（按文档顺序）。"""
    if not str(path or "").strip():
        return "错误：path 必填"
    ok, reason = permissions.check_filesystem(path, write=False)
    if not ok:
        return reason
    p = permissions.resolve(path)
    if not p or not os.path.isfile(p):
        return f"错误：文件不存在：{path}"
    ext = os.path.splitext(p)[1].lower()
    try:
        if ext == ".docx":
            data = _extract_docx_data(p)
            fmt = "docx"
        elif ext == ".doc":
            blocks, encs = _parse_doc_blocks(p)
            data = _extract_doc_blocks_data(blocks, encs)
            fmt = "doc"
        else:
            return "错误：doc_tables 仅支持 .doc / .docx"
    except ImportError as e:
        pkg = "olefile" if ext == ".doc" else "python-docx"
        return f"错误：缺少 {pkg}（请 pip_install {pkg}）：{e}"
    except Exception as e:
        return f"错误：表格提取失败：{e}"
    arrays = [t.get("rows") or [] for t in data.get("tables") or []]
    return json.dumps(
        {"path": p, "format": fmt, "count": len(arrays), "tables": arrays},
        ensure_ascii=False,
    )


@tool(
        {
            "type": "function",
            "function": {
                "name": "docx_outline",
                "description": "读取 .docx 标题结构索引 JSON：每节标题层级、字符数、段落数、表格数、表头列（含嵌套标题树）；先看结构再按节精读，长文档不必全文盲读",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": ".docx 文件绝对路径"},
                    },
                    "required": ["path"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='读取 Word 标题结构索引',
    preactivate=(('word', 'docx', '读取文档', '目录', '大纲', '结构'),),
)
def docx_outline(path):
    """读取 .docx 标题结构索引（标题树 + 每节字符/表格/表头统计）。"""
    if not str(path or "").strip():
        return "错误：path 必填"
    ok, reason = permissions.check_filesystem(path, write=False)
    if not ok:
        return reason
    p = permissions.resolve(path)
    if not p or not os.path.isfile(p):
        return f"错误：文件不存在：{path}"
    if not p.lower().endswith(".docx"):
        return "错误：docx_outline 仅支持 .docx（旧版 .doc 请用 doc_extract）"
    try:
        data = _extract_docx_data(p)
    except ImportError:
        return "错误：缺少 python-docx（请 pip_install python-docx）"
    except Exception as e:
        return f"错误：docx_outline 失败：{e}"
    items = _outline_from_sections(data.get("sections") or [])
    return json.dumps(
        {
            "path": p, "format": "docx",
            "total_chars": len(data.get("text") or ""),
            "paragraphs": data.get("paragraphs", 0),
            "tables": data.get("tables_count", 0),
            "images": data.get("images", 0),
            "outline": items,
            "tree": _nest_outline(items),
        },
        ensure_ascii=False,
    )


def _read_doc_source(source):
    """读取待转换的 Markdown/文本源文件（source 为空返回 (None, "")）。"""
    if not str(source or "").strip():
        return None, ""
    ok, reason = permissions.check_filesystem(source, write=False)
    if not ok:
        return None, reason
    sp = permissions.resolve(source)
    if not sp or not os.path.isfile(sp):
        return None, f"错误：源文件不存在：{source}"
    try:
        with open(sp, encoding="utf-8-sig", errors="replace") as f:
            return f.read(), ""
    except Exception as e:
        return None, f"错误：读取源文件失败：{e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "docx_build",
                "description": "把 Markdown/数据文本生成为带样式 .docx（标题层级、加粗/斜体/代码、列表、表格 Table Grid、中文字体 EastAsia）；支持 source 直接读 .md 转 Word；自动清洗 XML 非法字符，生成后自动 docx_check 验收；已有文件先备份 .bak",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": ".docx 输出绝对路径"},
                        "content": {"type": "string", "description": "Markdown 内容（或整理好的数据文本/表格）；与 source 二选一"},
                        "source": {"type": "string", "description": "可选：源 Markdown 文件路径（传入后自动读取并转换，content 可留空）"},
                        "style": {"type": "string", "description": "可选：样式预设 default/formal/blueprint（默认 default）"},
                    },
                    "required": ["path"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='生成带样式 Word 文档并验收',
    preactivate=(('word', 'docx', '生成文档', '导出word', '创建文档'),),
)
def docx_build(path, content="", style="default", source=""):
    """Markdown → 带样式 .docx：支持 content 文本或 source 文件路径；生成后 docx_check 验收。"""
    if not str(path or "").strip():
        return "错误：path 必填"
    if not str(path).lower().endswith(".docx"):
        return "错误：docx_build 仅支持 .docx 输出路径（其他格式用 create_doc）"
    ok, reason = permissions.check_filesystem(path, write=True)
    if not ok:
        return reason
    p = permissions.resolve(path)
    if not p:
        return "错误：path 非法"
    src_text, serr = _read_doc_source(source)
    if serr:
        return serr
    if src_text is not None:
        content = src_text
    if not str(content or "").strip():
        return "错误：需要提供 content（Markdown 内容）或 source（Markdown 文件路径）"
    try:
        from docx import Document  # noqa: F401
    except ImportError:
        return "未安装 python-docx，请先执行 pip_install python-docx 后重试"
    try:
        created = not os.path.exists(p)
        if not created:
            try:
                shutil.copy2(p, p + ".bak")
            # silent-except: 已有文件备份失败不阻断生成（覆盖前尽力备份）
            except Exception:
                pass
        _build_docx_markdown(p, _sanitize_xml_text(content or ""), style_name=str(style or "default"))
        permissions.audit("docx_build", p, f"docx {style}")
        return (
            f"已生成 Word 文档 {p}（{'新建' if created else '覆盖并备份 .bak'}，样式 {style}）"
            f"\n[docx_check] {_docx_check_summary(p)}"
        )
    except Exception as e:
        return f"错误：docx_build 失败：{e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "docx_check",
                "description": "验收 .docx 交付物：重新打开并返回段落数/表格数/标题数/字数/图片数/节数 JSON，确认文件能打开、结构没丢",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": ".docx 文件绝对路径"},
                    },
                    "required": ["path"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='验收 Word 交付物结构',
    preactivate=(('word', 'docx', '文档', '验收', '检查'),),
)
def docx_check(path):
    """验收 .docx：可重新打开 + 段落/表格/标题/字数/图片统计。"""
    if not str(path or "").strip():
        return "错误：path 必填"
    ok, reason = permissions.check_filesystem(path, write=False)
    if not ok:
        return reason
    p = permissions.resolve(path)
    if not p or not os.path.isfile(p):
        return f"错误：文件不存在：{path}"
    if not p.lower().endswith(".docx"):
        return "错误：docx_check 仅支持 .docx"
    try:
        data = _docx_check_data(p)
    except ImportError:
        return "错误：缺少 python-docx（请 pip_install python-docx）"
    except Exception as e:
        return f"错误：docx_check 失败（文件可能损坏/无法打开）：{e}"
    data["path"] = p
    return json.dumps(data, ensure_ascii=False)


@tool(
        {
            "type": "function",
            "function": {
                "name": "msg_read",
                "description": "读取 .msg Outlook 邮件（主题/发件人/正文/附件清单；依赖 extract_msg，缺失时返回安装指引）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": ".msg 文件绝对路径"},
                        "max_chars": {"type": "integer", "description": "可选：正文最多返回字符数（默认 20000）"},
                    },
                    "required": ["path"],
                },
            },
        },
    groups=['📧 邮件与消息'],
    phrases='读取邮件消息',
    preactivate=(('outlook', 'msg邮件', 'msg文件', '旧版doc', 'rtf'),),
)
def msg_read(path, max_chars=20000):
    """读取 .msg Outlook 邮件（依赖 extract_msg，缺失时返回安装指引），返回主题/发件人/正文/附件清单。"""
    p_or_err = _read_optional_text(path, max_chars)
    if p_or_err[0] is None:
        return p_or_err[1]
    p, limit = p_or_err
    try:
        import extract_msg
    except ImportError:
        return "错误：需要 extract_msg（pip install extract-msg）"
    try:
        msg = extract_msg.Message(p)
        attachments = [a.longFilename or a.shortFilename or "?" for a in (msg.attachments or [])]
        lines = [
            f"主题：{msg.subject}",
            f"发件人：{msg.sender}",
            f"收件人：{msg.to}",
            f"日期：{msg.date}",
        ]
        if attachments:
            lines.append(f"附件（{len(attachments)}）：{', '.join(attachments[:20])}")
        body = str(msg.body or "").strip()
        if body:
            lines.append("正文：")
            if len(body) > limit:
                body = body[:limit] + f"\n[正文已截断前 {limit} 字符]"
            lines.append(body)
        return "\n".join(lines)
    except Exception as e:
        return f"错误：读取 .msg 失败: {e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "archive_list",
                "description": "列出压缩包内容：.zip / .tar / .gz / .7z / .rar（7z/rar 依赖 py7zr/rarfile 库）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "压缩包绝对路径"},
                    },
                    "required": ["path"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='列出归档内容',
    preactivate=(('打包', '压缩成', '归档文件', '压缩包'), ('解压', '解包', '解压缩', '解压到')),
)
def archive_list(path):
    """列出压缩包内容：.zip / .tar / .gz / .7z / .rar（7z/rar 依赖 py7zr/rarfile 库）。"""
    p = permissions.resolve(path)
    if not p or not os.path.isfile(p):
        return f"错误：压缩包不存在：{path}"
    ok, reason = permissions.check_filesystem(p, write=False)
    if not ok:
        return reason
    ext = os.path.splitext(p)[1].lower()
    try:
        if ext in (".zip",):
            import zipfile
            with zipfile.ZipFile(p) as zf:
                infos = zf.infolist()
                lines = [f"压缩包 {path} 共 {len(infos)} 个条目："]
                for info in infos[:100]:
                    lines.append(f"· {info.filename}（{info.file_size} 字节）")
                if len(infos) > 100:
                    lines.append(f"… 其余 {len(infos) - 100} 个条目略")
                return "\n".join(lines)
        if ext in (".tar", ".gz", ".tgz"):
            import tarfile
            with tarfile.open(p) as tf:
                members = tf.getmembers()
                lines = [f"压缩包 {path} 共 {len(members)} 个条目："]
                for m in members[:100]:
                    lines.append(f"· {m.name}（{m.size} 字节）")
                if len(members) > 100:
                    lines.append(f"… 其余 {len(members) - 100} 个条目略")
                return "\n".join(lines)
        if ext == ".7z":
            import py7zr
            with py7zr.SevenZipFile(p, "r") as z:
                items = z.getnames()
                lines = [f"压缩包 {path} 共 {len(items)} 个条目："]
                for name in items[:100]:
                    lines.append(f"· {name}")
                if len(items) > 100:
                    lines.append(f"… 其余 {len(items) - 100} 个条目略")
                return "\n".join(lines)
        if ext == ".rar":
            import rarfile
            with rarfile.RarFile(p) as rf:
                infos = rf.infolist()
                lines = [f"压缩包 {path} 共 {len(infos)} 个条目："]
                for info in infos[:100]:
                    lines.append(f"· {info.filename}（{info.file_size} 字节）")
                if len(infos) > 100:
                    lines.append(f"… 其余 {len(infos) - 100} 个条目略")
                return "\n".join(lines)
        return f"错误：不支持的压缩格式 {ext or '（无扩展名）'}（支持 zip/tar/gz/7z/rar）"
    except ImportError as e:
        return f"错误：读取该格式需要额外依赖：{e}"
    except Exception as e:
        return f"错误：读取压缩包失败: {e}"


def _excel_rows_columns(data_rows):
    """C2: 从行数据推断列名：dict 行取首行 keys，否则返回 None（数组行无表头）。"""
    if data_rows and isinstance(data_rows[0], dict):
        return list(data_rows[0].keys())
    return None


def _excel_append_rows(ws, data_rows, cols):
    """C2: 把数据行写入 worksheet；dict 行按 cols 取字段（缺键补空），混合行健壮化。
    数组行保留原始类型（数字不转字符串），与 dict 行行为一致。"""
    if cols is not None:
        for row in data_rows:
            vals = [row.get(c, "") for c in cols] if isinstance(row, dict) else [""] * len(cols)
            ws.append(vals)
    else:
        for row in data_rows:
            ws.append(list(row) if isinstance(row, (list, tuple)) else [row])


@tool(
        {
            "type": "function",
            "function": {
                "name": "write_excel",
                "description": "写入 Excel：overwrite 覆盖(默认，备份.bak)/append 追加/update 覆盖指定区域。data=行数组或对象数组；sheets={表名:数据行} 多表。可选 header/start_cell/style/charts",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "输出文件绝对路径"},
                        "data": {"type": "array", "items": {}, "description": "数据行（sheets 提供时可传 []）"},
                        "sheet": {"type": "string", "description": "可选：工作表名（默认 Sheet1）"},
                        "mode": {"type": "string", "description": "可选：overwrite 覆盖（默认）/ append 追加到已有文件末尾 / update 覆盖指定 sheet 的起始区域（保留其余单元格与格式）"},
                        "sheets": {"type": "object", "description": "可选：{表名: 数据行} 多表，与 data 二选一"},
                        "header": {"type": "boolean", "description": "可选：是否写入表头行（默认自动：dict 数据写键名；数组数据不写，可用 headers 指定）"},
                        "headers": {"type": "array", "items": {"type": "string"}, "description": "可选：表头数组（数组数据且 header=true 时写第一行）"},
                        "start_cell": {"type": "string", "description": "可选：起始单元格（如 A1/B2），从该处写入（覆盖/update 用）；默认从 A1 顺序写"},
                        "style": {"type": ["boolean", "object"], "description": "可选：true=表头加粗+蓝底+冻结首行+自动筛选+自适应列宽；或 {bold_header,fill,freeze,autofilter,autofit,fill_color} 细调"},
                        "charts": {"type": "array", "items": {}, "description": "可选：在数据旁内嵌原生图表，每项 {type:bar/line/pie, title, categories(类目数组或列引用), values(数值数组/列引用), series_name}"},
                    },
                    "required": ["path", "data"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='写 Excel',
    preactivate=(('表格', 'excel', 'csv', '报表'),),
)
def write_excel(path, data, sheet="Sheet1", mode="overwrite", sheets=None,
                header=None, headers=None, start_cell="", style=None, charts=None):
    """写入 Excel（.xlsx）：overwrite / append / update；支持表头/样式/起始格/原生图表。"""
    try:
        from openpyxl import Workbook, load_workbook
        from openpyxl.utils.cell import column_index_from_string, coordinate_from_string
    except ImportError:
        return "错误：需要 openpyxl（pip install openpyxl）"
    if not path or not str(path).strip():
        return "错误：path 必填"
    if mode not in ("overwrite", "append", "update"):
        return "错误：mode 仅支持 overwrite（覆盖）/ append（追加）/ update（更新指定区域）"
    p = permissions.resolve(path)
    if not p:
        return "错误：路径无效"
    # 扩展名守卫：曾出现模型把 xlsx 二进制写进 .csv，随后 read_csv 报
    # "new-line character seen in unquoted field"（实为 zip 头被当文本解析）。
    # 在写盘前明确拒绝，避免生成损坏的 CSV。
    if not str(p).lower().endswith((".xlsx", ".xlsm")):
        return "错误：write_excel 只接受 .xlsx/.xlsm 路径；写 CSV 请用 write_file"
    ok, reason = permissions.check_filesystem(p, write=True)
    if not ok:
        return reason
    # 起始格解析（A1 / B2 / C3 等）
    start_r = 1
    start_c = 1
    if str(start_cell or "").strip():
        try:
            sc = str(start_cell).strip().upper()
            col_let, row_num = coordinate_from_string(sc)
            start_c = column_index_from_string(col_let)
            start_r = int(row_num)
        except Exception:
            return f"错误：start_cell 格式无效：{start_cell}（应如 A1 / B2）"
    # 归一化写入计划
    if sheets is not None:
        if not isinstance(sheets, dict) or not sheets:
            return "错误：sheets 必须是 {表名: 数据行} 的非空对象"
        plan = {str(k)[:31]: v for k, v in sheets.items()}
        for sname, rows in plan.items():
            if not isinstance(rows, list):
                return f"错误：表 {sname} 的数据必须是数组"
    else:
        if not isinstance(data, list):
            return "错误：data 必须是非空数组"
        plan = {str(sheet or "Sheet1")[:31]: data}
    try:
        if mode == "update":
            if not os.path.isfile(p):
                return f"错误：update 模式要求文件已存在：{p}"
            wb = load_workbook(p)
        elif mode == "append":
            if not os.path.isfile(p):
                return f"错误：append 模式要求文件已存在：{p}"
            wb = load_workbook(p)
        else:  # overwrite
            had_existing = os.path.isfile(p)
            if had_existing:
                try:
                    shutil.copy2(p, p + ".bak")
                except Exception:
                    pass
            wb = Workbook()
            wb.remove(wb.active)
        total = 0
        header_written_rows = []  # (ws, header_row) for style
        for sname, rows in plan.items():
            if sname in wb.sheetnames:
                ws = wb[sname]
                ws_existed = True
            elif mode in ("append", "update") and sname == "Sheet1" and wb.sheetnames and wb.sheetnames == ["Sheet"]:
                # 兼容：默认表名 Sheet1 与 openpyxl 默认活动表 "Sheet" 不一致。
                # append/update 到既有文件且目标恰好是默认名、文件只有一张默认 "Sheet" 时，
                # 落到该活动表（不新建同名空表，避免写进一张用户看不见的 Sheet1）。
                ws = wb[wb.sheetnames[0]]
                ws_existed = True
            else:
                ws = wb.create_sheet(sname)
                ws_existed = False
            cols = _excel_rows_columns(rows)  # dict 数据 → 键名；数组数据 → None
            if cols is None and headers:
                cols = [str(h) for h in headers]
            # 表头开关：显式 header 优先；否则仅对"本调用新建的表"自动写表头
            write_header = bool(header) if header is not None else (cols is not None and not ws_existed)
            # 起始行定位
            if mode == "append" and ws_existed:
                # 已有表：追加到内容末尾（不重写表头）
                write_header = False
                cur_r = (ws.max_row or 0) + 1
                if cur_r < 1:
                    cur_r = 1
            elif mode == "append" and not ws_existed:
                cur_r = 1  # 新建表从 A1 起，含表头
            elif mode == "update":
                # 覆盖指定起始区域（默认 A1），保留该区域外其它单元格
                write_header = bool(header)  # update 只在显式要求时才写表头，避免覆盖既有表头
                cur_r = start_r
            else:  # overwrite
                cur_r = start_r
            if write_header and cols:
                for j, colname in enumerate(cols):
                    ws.cell(row=cur_r, column=start_c + j, value=colname)
                header_written_rows.append((ws, cur_r))
                cur_r += 1
            # 写数据：按「行的实际类型」分发，而非按 cols 是否非空。
            # 修复 Bug：数组行 + 显式 headers 时，cols 被 headers 填成非 None → 原代码误走
            # dict 分支 → 数组行被当非 dict 填全空串 → 报"已写入 N 行"却丢数据（假成功）。
            # 现改为看数据首行：dict 行按 cols 取字段（缺键补空），数组/tuple 行按位置写入。
            first = next((r for r in rows if r is not None), None)
            if isinstance(first, dict):
                for row in rows:
                    vals = [row.get(c, "") for c in cols] if isinstance(row, dict) else [""] * len(cols)
                    for j, v in enumerate(vals):
                        ws.cell(row=cur_r, column=start_c + j, value=v)
                    cur_r += 1
            else:
                for row in rows:
                    seq = list(row) if isinstance(row, (list, tuple)) else [row]
                    for j, v in enumerate(seq):
                        ws.cell(row=cur_r, column=start_c + j, value=v)
                    cur_r += 1
            total += len(rows)
        # 统一应用样式（表头加粗/冻结/筛选/列宽），取各表实际写入的头行
        if style:
            for _sname, _rows in plan.items():
                _ws2 = wb[_sname]
                _ncol = max((len(r) for r in _rows), default=0)
                # 找本表是否写了表头
                _hrow = None
                for _wi, _hr in header_written_rows:
                    if _wi is _ws2:
                        _hrow = _hr
                        break
                _excel_apply_style(_ws2, header_row=_hrow,
                                   ncols=_ncol or (_ws2.max_column or 1),
                                   style_spec=style)
        # 原生图表
        if charts:
            for cspec in (charts if isinstance(charts, list) else [charts]):
                _excel_embed_chart(wb, cspec)
        os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
        wb.save(p)
        if mode == "append":
            return f"已追加 Excel 至 {p}（{total} 行，{len(plan)} 个工作表）"
        if mode == "update":
            return f"已更新 Excel {p}（{total} 行写入，保留其余单元格与格式）"
        warn = (
            "（原文件已备份为 .bak；原文件的其它工作表/公式/样式/图表不保留，如需保留请改用 mode=append/update）"
            if had_existing
            else ""
        )
        return f"已写入 Excel 至 {p}（{total} 行，{len(plan)} 个工作表）{warn}"
    except Exception as e:
        return f"错误：写入 Excel 失败: {e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "xlsx_edit",
                "description": "就地编辑 .xlsx 指定单元格（保留其它单元格、公式、样式、其它工作表）。cells 传 {\"A1\":值,\"B2\":值,...}，值可为字符串/数字/公式字符串（以 = 开头原样写入公式）；数值/文本由所传值类型自行决定",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": ".xlsx 文件绝对路径"},
                        "cells": {"type": "object", "description": "必填：{单元格坐标: 值}，如 {\"A1\":\"标题\",\"C5\":\"=SUM(C1:C4)\"}"},
                        "sheet": {"type": "string", "description": "可选：工作表名（默认活动表）"},
                    },
                    "required": ["path", "cells"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='编辑 Excel 单元格',
    preactivate=(('表格', 'excel', 'csv', '报表'),),
)
def xlsx_edit(path, cells, sheet=""):
    """就地编辑 .xlsx 单元格：保留其它内容/格式。值以 = 开头按公式写入。"""
    try:
        from openpyxl import load_workbook
        from openpyxl.utils.cell import coordinate_from_string as _cfs
    except ImportError:
        return "错误：需要 openpyxl（pip install openpyxl）"
    if not str(path or "").strip():
        return "错误：path 必填"
    if not isinstance(cells, dict) or not cells:
        return "错误：cells 必须是 {单元格: 值} 的非空对象"
    p = permissions.resolve(path)
    if not p or not os.path.isfile(p):
        return f"错误：文件不存在：{path}"
    if not p.lower().endswith(".xlsx"):
        return "错误：仅支持 .xlsx"
    ok, reason = permissions.check_filesystem(p, write=True)
    if not ok:
        return reason
    try:
        try:
            shutil.copy2(p, p + ".bak")
        except Exception:
            pass
        wb = load_workbook(p)  # 默认保留公式与格式
        if str(sheet or "").strip():
            if sheet not in wb.sheetnames:
                return f"错误：工作表不存在：{sheet}"
            ws = wb[sheet]
        else:
            ws = wb.active
        updated = 0
        for coord, val in cells.items():
            c = str(coord).strip().upper()
            try:
                _cfs(c)
            except Exception:
                return f"错误：非法单元格坐标：{coord}"
            # 值归一化：None 清空；布尔/数字保留；以 = 开头写公式
            if val is None:
                ws[c] = None
            elif isinstance(val, str) and val.lstrip().startswith("="):
                ws[c] = val  # openpyxl 视 = 开头为公式
            elif isinstance(val, bool):
                ws[c] = val
            else:
                ws[c] = val
            updated += 1
        os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
        wb.save(p)
        permissions.audit("xlsx_edit", p, f"{updated} 个单元格")
        return f"已更新 {updated} 个单元格：{p}（保留其它内容/公式/样式，原文件备份 .bak）"
    except Exception as e:
        return f"错误：Excel 编辑失败: {e}"


def _excel_apply_style(ws, header_row, ncols, style_spec):
    """给工作表加样式：表头加粗/填色/冻结/筛选/自适应列宽。
    style_spec=True 用默认；或 dict：{bold_header,fill,freeze,autofilter,autofit,fill_color}。"""
    try:
        from openpyxl.styles import Font, PatternFill
        from openpyxl.utils import get_column_letter
    except Exception:
        return
    st = dict(style_spec) if isinstance(style_spec, dict) else {}
    fill_color = str(st.get("fill_color") or "2B4C7E").lstrip("#")
    ncols = max(int(ncols or 0), 1)
    if header_row is not None and st.get("bold_header", True):
        try:
            fill = PatternFill(start_color=fill_color, end_color=fill_color, fill_type="solid")
            for j in range(1, ncols + 1):
                c = ws.cell(row=header_row, column=j)
                c.font = Font(bold=True, color="FFFFFF")
                c.fill = fill
        except Exception:
            pass
    if st.get("freeze", True) and header_row is not None:
        try:
            ws.freeze_panes = ws.cell(row=header_row + 1, column=1).coordinate
        except Exception:
            pass
    if st.get("autofilter", True) and header_row is not None:
        try:
            last_col = get_column_letter(ncols)
            ws.auto_filter.ref = f"A{header_row}:{last_col}{max(header_row + 1, ws.max_row or header_row + 1)}"
        except Exception:
            pass
    if st.get("autofit", True):
        try:
            for j in range(1, ncols + 1):
                col_letter = get_column_letter(j)
                maxlen = 8
                for r in range(1, min((ws.max_row or 1) + 1, 200)):
                    v = ws.cell(row=r, column=j).value
                    if v is not None:
                        ln = len(str(v))
                        if ln > maxlen:
                            maxlen = ln
                ws.column_dimensions[col_letter].width = min(maxlen * 1.2 + 2, 50)
        except Exception:
            pass


def _excel_embed_chart(wb, cspec):
    """在工作簿末尾追加一张带原生图表的图表面板（bar/line/pie/scatter）。

    cspec：{type, title, categories:[类目], values:[数值] 或 {系列名:[数值],...}}。
    数组先写入图表面板列，再以 Reference 建图，避免引用错位。
    """
    try:
        from openpyxl.chart import BarChart, LineChart, PieChart, Reference
        from openpyxl.chart import Series as _CSeries
        from openpyxl.chart.series import SeriesLabel as _SL
    except Exception:
        return
    try:
        ctype = str(cspec.get("type") or "bar").lower()
        title = str(cspec.get("title") or "")
        chart_sheet = wb.create_sheet(title or f"{ctype}chart")
        cats = cspec.get("categories") or []
        if not isinstance(cats, (list, tuple)):
            cats = []
        vals = cspec.get("values") or []
        # 归一化为 {系列名: 数值列表}
        if isinstance(vals, dict):
            series = {str(k): v for k, v in vals.items() if isinstance(v, (list, tuple))}
            if not cats:
                cats = list(range(1, max((len(v) for v in series.values()), default=0) + 1))
        elif isinstance(vals, (list, tuple)) and vals and isinstance(vals[0], dict):
            series = {}
            for item in vals:
                name = str(item.get("name") or f"系列{len(series) + 1}")
                d = item.get("data") or []
                if isinstance(d, (list, tuple)):
                    series[name] = d
        else:
            series = {"数据": list(vals) if isinstance(vals, (list, tuple)) else []}
        if not series:
            return
        n = max((len(v) for v in series.values()), default=0)
        if not cats and n:
            cats = list(range(1, n + 1))
        # 写入图表面板列：A=类目，B..=各系列
        for i, c in enumerate(cats):
            chart_sheet.cell(row=2 + i, column=1, value=c)
        col_idx = 2
        for _sname, sdata in series.items():
            for i, v in enumerate(sdata):
                chart_sheet.cell(row=2 + i, column=col_idx, value=v)
            col_idx += 1
        # 建图
        if ctype == "pie":
            chart = PieChart()
        elif ctype == "line":
            chart = LineChart()
        elif ctype == "scatter":
            chart = None
        else:
            chart = BarChart()
        cat_ref = Reference(chart_sheet, min_col=1, min_row=2, max_row=2 + max(n - 1, 0))
        if ctype == "scatter":
            from openpyxl.chart import ScatterChart as _SC
            chart = _SC()
            for si, (sname, sdata) in enumerate(series.items()):
                # x 用序号列（复制到 C 之后的空列避免与类目冲突）
                xcol = col_idx + si
                for i in range(len(sdata)):
                    chart_sheet.cell(row=2 + i, column=xcol, value=i + 1)
                yref = Reference(chart_sheet, min_col=2 + si, min_row=2, max_row=2 + len(sdata) - 1)
                xref = Reference(chart_sheet, min_col=xcol, min_row=2, max_row=2 + len(sdata) - 1)
                s = _CSeries(yref, xvalues=xref, title=_SL(v=str(sname)))
                chart.series.append(s)
        else:
            for si, (sname, _sdata) in enumerate(series.items()):
                data_ref = Reference(chart_sheet, min_col=2 + si, min_row=1, max_row=1 + max(n, 0))
                # 系列名放第一行以便 add_data from_rows
                chart_sheet.cell(row=1, column=2 + si, value=sname)
            data_ref = Reference(chart_sheet, min_col=2, min_row=1, max_col=2 + len(series) - 1, max_row=1 + n)
            chart.add_data(data_ref, titles_from_data=True)
            if ctype != "pie":
                chart.set_categories(cat_ref)
        if title:
            chart.title = title
        chart_sheet.add_chart(chart, "E2")
        try:
            chart_sheet.sheet_view.showGridLines = False
        except Exception:
            pass
    except Exception:
        pass


def _chart_cjk_fonts():
    """C3: 探测系统可用的中文字体（Windows/macOS/Linux），返回 matplotlib sans-serif 候选。
    硬编码单字体在 Linux/无 YaHei 环境会中文变方块；这里按系统字体表实测筛选。"""
    try:
        from matplotlib import font_manager
        available = {f.name for f in font_manager.fontManager.ttflist}
        candidates = [
            "Microsoft YaHei", "SimHei",  # Windows
            "PingFang SC", "Hiragino Sans GB", "Heiti SC", "STHeiti",  # macOS
            "Noto Sans CJK SC", "Source Han Sans SC", "Source Han Sans CN",  # Linux
            "WenQuanYi Zen Hei", "WenQuanYi Micro Hei", "AR PL UMing CN",
            "DejaVu Sans",  # 兜底（无中文但保证不崩）
        ]
        hits = [c for c in candidates if c in available]
        return hits or ["DejaVu Sans"]
    except Exception:
        return ["DejaVu Sans"]


def _chart_parse_series(data):
    """C3: 把 chart_data 的 data 归一化为 [{"name", "xs", "ys"}] 系列列表（兼容旧单系列格式）。
    多系列：data=[{"name":"A","data":[1,2,3]}, {"name":"B","data":[[x,y],...]}]（data 支持数值数组 /
    [x,y] 对数组 / {"x":[], "y":[]} 对象）。"""
    if isinstance(data, dict) and isinstance(data.get("series"), list):
        data = data["series"]
    if not isinstance(data, list) or not data:
        raise ValueError("data 必须是非空数组")

    def to_float(v):
        try:
            return float(v or 0)
        except (TypeError, ValueError):
            raise ValueError(f"非数值数据：{v!r}（请只传数字）") from None

    first = data[0]
    if isinstance(first, dict) and "data" in first:
        # 多系列：每项 {"name","data":[...]} 或 {"name","data":{"x":[],"y":[]}}
        series = []
        for item in data:
            if not isinstance(item, dict) or "data" not in item:
                raise ValueError(f"多系列项必须是 {{name, data}} 对象：{item!r}")
            name = str(item.get("name", f"系列{len(series) + 1}"))
            rows = item["data"]
            if isinstance(rows, dict) and "y" in rows:
                xs = [to_float(v) for v in rows.get("x", [])] or list(range(len(rows["y"])))
                ys = [to_float(v) for v in rows["y"]]
            elif rows and isinstance(rows[0], (list, tuple)) and len(rows[0]) >= 2:
                xs = [str(r[0]) for r in rows]
                ys = [to_float(r[1]) for r in rows]
            elif rows and isinstance(rows[0], dict) and "y" in rows[0]:
                xs = [str(d.get("x", "")) for d in rows]
                ys = [to_float(d.get("y", 0)) for d in rows]
            else:
                xs = list(range(len(rows)))
                ys = [to_float(v) for v in rows]
            series.append({"name": name, "xs": xs, "ys": ys})
        return series
    # 旧单系列格式
    if isinstance(first, dict) and "x" in first:
        xs = [str(d.get("x", "")) for d in data]
        ys = [to_float(d.get("y", 0)) for d in data]
    elif isinstance(first, (list, tuple)) and len(first) >= 2:
        xs = [str(r[0]) for r in data]
        ys = [to_float(r[1]) for r in data]
    else:
        xs = list(range(len(data)))
        ys = [to_float(x) for x in data]
    return [{"name": "数据", "xs": xs, "ys": ys}]


@tool(
        {
            "type": "function",
            "function": {
                "name": "chart_data",
                "description": "数据可视化：生成图表 PNG（matplotlib）。单系列 data 传 [x,y] 数组/对象数组/数值数组；多系列传 [{\"name\":\"A\",\"data\":[...]},...]；kind: line/bar/pie/scatter（pie 仅单系列）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "data": {"type": "array", "items": {}, "description": "数据：单系列 [[x,y],...] 或 [{\"x\":..,\"y\":..},...] 或 [数值,...]；多系列 [{\"name\":\"A\",\"data\":[数值 或 [x,y] 或 {\"x\":[],\"y\":[]}]},...]"},
                        "path": {"type": "string", "description": "输出 PNG 绝对路径"},
                        "kind": {"type": "string", "description": "可选：line/bar/pie/scatter（默认 line）"},
                        "title": {"type": "string", "description": "可选：图表标题"},
                        "x_label": {"type": "string", "description": "可选：X 轴标签"},
                        "y_label": {"type": "string", "description": "可选：Y 轴标签"},
                    },
                    "required": ["data", "path"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='数据可视化图表（线/柱/饼/散点）',
    preactivate=(('图片', '图像', '截图', '看图', '图表', '视觉执行', '视觉闭环', '屏幕操作'), ('表格', 'excel', 'csv', '报表')),
)
def chart_data(data, path, kind="line", title="", x_label="", y_label=""):
    """数据可视化：生成图表 PNG（matplotlib）。单系列 data 为 [x1,x2,...] / [[x,y],...] /
    [{"x":..,"y":..}]；多系列为 [{"name":"A","data":[...]},...]。kind: line/bar/pie/scatter。"""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        # C3: 系统字体探测（Windows/macOS/Linux 通用），避免中文变方块
        plt.rcParams["font.sans-serif"] = _chart_cjk_fonts()
        plt.rcParams["axes.unicode_minus"] = False
    except ImportError:
        return "错误：需要 matplotlib（pip install matplotlib）"
    if not path or not str(path).strip():
        return "错误：path 必填"
    if not isinstance(data, list) or not data:
        return "错误：data 必须是非空数组"
    p = permissions.resolve(path)
    if not p:
        return "错误：路径无效"
    ok, reason = permissions.check_filesystem(p, write=True)
    if not ok:
        return reason
    try:
        series_list = _chart_parse_series(data)
        # NaN/inf 无法绘制：matplotlib 静默出空图，先挡掉
        for s in series_list:
            if any(v != v or v in (float("inf"), float("-inf")) for v in s["ys"]):
                return "错误：数据包含 NaN 或无穷值，请清洗后重试"
        k = str(kind or "line").lower()
        if k not in ("line", "bar", "pie", "scatter"):
            return f"错误：kind 非法：{kind}（支持 line/bar/pie/scatter）"
        multi = len(series_list) > 1
        if k == "pie":
            if multi:
                return "错误：饼图仅支持单系列数据，请合并为一份后重试"
            if len(series_list[0]["ys"]) > 20:
                return "错误：饼图最多支持 20 个数据点，请聚合后重试"
            if not any(v > 0 for v in series_list[0]["ys"]):
                return "错误：饼图需要至少一个正值数据"
        if _dc.CHART_THEME == "light":
            face = "#ffffff"
            grid = "#d5e4ec"
            tick = "#5c7a96"
            title_c = "#14283f"
            chart_bg = "#f5f9fc"
            palette = ["#00a3c8", "#ff7f50", "#9acd32", "#9370db", "#ffb800",
                       "#ff6b81", "#5cb85c", "#6c8ebf", "#e07020", "#b554c8"]
        else:
            face = "#0a101f"
            grid = "#14203a"
            tick = "#9db0d1"
            title_c = "#e9f1ff"
            chart_bg = "#0a101f"
            palette = ["#00d4ff", "#ff9e6d", "#b8e986", "#c9a8ff", "#ffd700",
                       "#ff8fa3", "#7ee07e", "#8fb8e8", "#f09a55", "#dd88f0"]
        fig, ax = plt.subplots(figsize=(8, 5), dpi=110, facecolor=face)
        ax.set_facecolor(chart_bg)
        for spine in ax.spines.values():
            spine.set_color(grid)
        ax.tick_params(colors=tick)
        ax.xaxis.label.set_color(tick)
        ax.yaxis.label.set_color(tick)
        ax.title.set_color(title_c)
        ax.grid(color=grid)
        total_pts = 0
        for idx, s in enumerate(series_list):
            color = palette[idx % len(palette)]
            xs, ys = s["xs"], s["ys"]
            total_pts += len(ys)
            if k == "bar":
                ax.bar(xs, ys, color=color, label=s["name"] if multi else None)
            elif k == "pie":
                ax.pie(ys, labels=xs, autopct="%1.1f%%", textprops={"color": title_c})
            elif k == "scatter":
                # 保留用户传入的 x 坐标（此前 range(len(ys)) 会把 x 丢弃成序号）
                ax.scatter(xs, ys, color=color, label=s["name"] if multi else None)
            else:
                ax.plot(xs, ys, color=color, marker="o", markersize=4, label=s["name"] if multi else None)
        if multi:
            ax.legend()
        if title:
            ax.set_title(str(title))
        if x_label:
            ax.set_xlabel(str(x_label))
        if y_label:
            ax.set_ylabel(str(y_label))
        fig.tight_layout()
        os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
        fig.savefig(p)
        plt.close(fig)
        size = os.path.getsize(p) if os.path.exists(p) else 0
        return f"已生成图表至 {p}（{size} 字节，{k} 图，{len(series_list)} 系列，{total_pts} 个数据点）"
    except Exception as e:
        return f"错误：生成图表失败: {e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "database_query",
                "description": "对本地 SQLite 数据库执行只读查询（仅 SELECT/PRAGMA，最多 200 行），数据库文件须在允许目录内",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "db_path": {"type": "string", "description": "SQLite 数据库文件绝对路径"},
                        "sql": {"type": "string", "description": "只读 SQL 语句（SELECT / PRAGMA）"},
                        "max_rows": {"type": "integer", "description": "可选：返回行数上限（默认 20）"},
                    },
                    "required": ["db_path", "sql"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='SQLite 只读查询',
    preactivate=(('数据库', 'sql', 'mysql', 'postgres'),),
)
def database_query(db_path, sql, max_rows=20):
    """对本地 SQLite 数据库执行只读查询（SELECT/PRAGMA），路径需在允许目录内。"""
    if not db_path or not str(db_path).strip():
        return "错误：请提供数据库文件路径"
    if not sql or not str(sql).strip():
        return "错误：请提供 SQL 查询语句"
    ok, reason = permissions.check_filesystem(str(db_path), write=False)
    if not ok:
        return reason
    stmt = str(sql).strip()
    if not _readonly_stmt(stmt):
        return "错误：仅允许只读查询（SELECT / PRAGMA）"
    p = permissions.resolve(str(db_path))
    if not p or not os.path.exists(p):
        return f"错误：数据库文件不存在：{p}"
    try:
        import sqlite3
        import time as _t
        import urllib.parse

        # 路径含 ?/# 时按 URI 查询参数解析，需先 percent-encode
        conn = sqlite3.connect(
            f"file:{urllib.parse.quote(p)}?mode=ro", uri=True, timeout=5
        )
        try:
            # L3: SQL 层强制 LIMIT——仅 fetchmany 截断不够，无 LIMIT 的查询仍会全量执行
            limit = 20
            try:
                limit = clamp_int(max_rows, 20, lo=1, hi=200)
            except (TypeError, ValueError):
                pass
            stmt = force_limit(stmt, limit)
            # L3: 语句级超时（progress handler 每 500 条虚拟机指令检查一次，超时中断）
            _q_start = _t.monotonic()
            def _q_timeout():
                return 1 if _t.monotonic() - _q_start > _SQLITE_QUERY_TIMEOUT_S else 0
            conn.set_progress_handler(_q_timeout, 500)
            cur = conn.cursor()
            cur.execute(stmt)
            if cur.description is None:
                return "执行成功（无结果集）"
            cols = [d[0] for d in cur.description]
            rows = cur.fetchmany(limit)
            lines = [f"查询结果（{len(rows)} 行）:", " | ".join(str(c) for c in cols)]
            for r in rows:
                cells = _truncate_cells(r)
                lines.append(" | ".join(cells))
            if len(rows) >= limit:
                lines.append("⚠ 已达行数上限，如需更多请缩小范围后分页查询")
            return "\n".join(lines)
        finally:
            try:
                conn.set_progress_handler(None, 0)
            except Exception:
                pass
            conn.close()
    except Exception as e:
        return f"错误：查询失败: {e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "database_execute",
                "description": "数据库写操作（UPDATE/INSERT/DELETE/DDL）。高危：变更前自动备份 + 审计；SQLite 的 connection 为数据库文件路径，mysql/postgres 用 db_config.json 的连接名",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "db_type": {"type": "string", "description": "sqlite / mysql / postgres"},
                        "connection": {"type": "string", "description": "sqlite=数据库文件绝对路径；mysql/postgres=连接名（默认 default）"},
                        "sql": {"type": "string", "description": "写操作 SQL（UPDATE/INSERT/DELETE/DDL）。是否强制 UPDATE/DELETE 带 WHERE 由用户配置（环境变量 WHALETALK_DB_REQUIRE_WHERE，默认 0=不强制）；无 WHERE 会全表生效，需自行判断"},
                        "backup": {"type": "boolean", "description": "可选：变更前备份（默认 true）"},
                    },
                    "required": ["db_type", "sql", "connection"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='数据库写操作（SQLite/MySQL/PG，带审批）',
    preactivate=(('数据库写', '插入数据', '改数据库', '删除记录', 'update语句'),),
)
def database_execute(db_type="sqlite", connection="default", sql="", backup=True):
    """数据库写操作（UPDATE/INSERT/DELETE/DDL）。高危工具，走审批流 + 审计。
    db_type: sqlite / mysql / postgres；sqlite 的 connection 为数据库文件绝对路径。"""
    stmt = str(sql or "").strip()
    if not stmt:
        return "错误：sql 必填"
    if not stmt.lstrip().upper().startswith(("UPDATE", "INSERT", "DELETE", "CREATE", "DROP", "ALTER", "REPLACE")):
        return "错误：database_execute 仅用于写操作；只读查询请用 database_query*"
    # 无 WHERE 的 UPDATE/DELETE：是否拦由用户配置（默认不拦；WHALETALK_DB_REQUIRE_WHERE=1 才强制）
    _req_where = str(os.environ.get("WHALETALK_DB_REQUIRE_WHERE", "0")).strip().lower()
    if (_req_where not in ("0", "false", "no", "")
            and stmt.lstrip().upper().startswith(("UPDATE", "DELETE"))
            and not re.search(r"\bWHERE\b", stmt, re.I)):
        return "错误：UPDATE/DELETE 未带 WHERE（当前配置强制 WHERE；设 WHALETALK_DB_REQUIRE_WHERE=0 可关闭）"
    dbtype = str(db_type or "sqlite").lower()
    try:
        if dbtype == "sqlite":
            return _db_execute_sqlite(str(connection or "").strip(), stmt, bool(backup))
        if dbtype == "mysql":
            return _db_execute_mysql(str(connection or "default"), stmt, bool(backup))
        if dbtype == "postgres":
            return _db_execute_postgres(str(connection or "default"), stmt, bool(backup))
        return f"错误：不支持的数据库类型：{db_type}（支持 sqlite / mysql / postgres）"
    except Exception as e:
        return f"错误：数据库执行失败: {e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "pdf_extract",
                "description": "从 PDF 提取文本（按页）、表格（Markdown 格式）或元数据；支持页码范围（如 1-5）。扫描件会提示改用 ocr_image",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "PDF 文件绝对路径（须在允许目录内）"},
                        "pages": {"type": "string", "description": "可选：页码范围，如 '1-5' / '3' / 'all'（默认 all）"},
                        "mode": {"type": "string", "description": "可选：text（文本，默认）/ table（表格）/ meta（元数据）"},
                    },
                    "required": ["path"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='提取 PDF 文本',
    preactivate=(('pdf', '转pdf', 'pdf提取', 'pdf生成', '读pdf'),),
)
def pdf_extract(path, pages="all", mode="text"):
    """从 PDF 提取文本（按页）/ 表格（Markdown）/ 元数据；支持页码范围与扫描件提示。"""
    if not str(path or "").strip():
        return "错误：path 必填"
    ok, reason = permissions.check_filesystem(path, write=False)
    if not ok:
        return reason
    p = permissions.resolve(path)
    if not p or not os.path.isfile(p):
        return f"错误：文件不存在：{path}"
    try:
        import fitz  # PyMuPDF
    except ImportError:
        return "未安装 PyMuPDF，请先执行 pip_install PyMuPDF 后重试"
    m = str(mode or "text").lower()
    if m not in ("text", "table", "meta"):
        return f"错误：mode 仅支持 text / table / meta，收到：{mode}"
    try:
        doc = fitz.open(p)
        try:
            if doc.is_encrypted:
                return "PDF 已加密，暂不支持密码解密，请先移除密码后重试"
            total = doc.page_count
            if total == 0:
                return "PDF 为空文档"
            page_list = _parse_page_range(pages, total)
            if page_list is None:
                return f"错误：页码范围非法（应为 1-{total} 内逗号/连字符组合或 all）：{pages}"
            if m == "meta":
                md = doc.metadata or {}
                return "\n".join([
                    f"文件名: {os.path.basename(p)}",
                    f"页数: {total}",
                    f"标题: {md.get('title') or '（无）'}",
                    f"作者: {md.get('author') or '（无）'}",
                    f"主题: {md.get('subject') or '（无）'}",
                    f"创建时间: {md.get('creationDate') or '（无）'}",
                    f"修改时间: {md.get('modDate') or '（无）'}",
                    f"格式: {md.get('format') or '? '}",
                ])
            out = [f"文件名: {os.path.basename(p)}", f"页数: {total}"]
            out_len = sum(len(x) for x in out)
            truncated_hint = "\n[输出较长已截断，可用 pages= 指定页码范围分段提取]"
            if m == "text":
                for i in page_list:
                    page = doc.load_page(i - 1)
                    seg = f"\n--- 第{i}页 ---\n"
                    text = page.get_text("text").strip()
                    if not text:
                        seg += "（本页无文本层，疑似扫描件；可先用 web_screenshot/pdf 导出页面图片再用 ocr_image 识别）"
                    else:
                        seg += text
                    if over_limit(out_len + len(seg), PDF_EXTRACT_MAX_OUTPUT):
                        out.append(truncated_hint)
                        break
                    out.append(seg)
                    out_len += len(seg)
            else:  # table
                if not hasattr(doc.load_page(0), "find_tables"):
                    return "错误：当前 PyMuPDF 版本过低，表格提取需要 PyMuPDF 1.23+（可升级：pip_install PyMuPDF --upgrade，或改用 mode=text）"
                for i in page_list:
                    page = doc.load_page(i - 1)
                    seg_parts = [f"\n--- 第{i}页 表格 ---"]
                    try:
                        tables = page.find_tables()
                        found = False
                        for ti, tb in enumerate(tables.tables, 1):
                            data = tb.extract()
                            if not data:
                                continue
                            found = True
                            seg_parts.append(f"表格 {ti}:")
                            seg_parts.append(_table_to_md(data))
                        if not found:
                            seg_parts.append("（本页未检测到表格）")
                    except Exception:
                        seg_parts.append("（表格提取失败，可改用 mode=text 提取文本）")
                    seg = "\n".join(seg_parts)
                    if over_limit(out_len + len(seg), PDF_EXTRACT_MAX_OUTPUT):
                        out.append(truncated_hint)
                        break
                    out.append(seg)
                    out_len += len(seg)
            result = "\n".join(out)
            if over_limit(len(result), PDF_EXTRACT_MAX_OUTPUT):
                result = result[:PDF_EXTRACT_MAX_OUTPUT] + truncated_hint
            return result
        finally:
            doc.close()
    except Exception as e:
        return f"错误：PDF 读取失败: {e}"


# ── Markdown → HTML（供 pdf_create 收敛到 HTML 渲染管线）──
def _md_escape(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _mdtext_inline(s):
    t = _md_escape(s)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    t = re.sub(r"!\[([^\]]*)\]\(([^)\s]+)\)", r'<img src="\2" alt="\1">', t)
    t = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", r'<a href="\2">\1</a>', t)
    t = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", t)
    t = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", t)
    return t


def _md_to_html(md):
    lines = str(md or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out = []
    i, n = 0, len(lines)
    while i < n:
        line = lines[i]
        if line.strip().startswith("```"):
            i += 1
            buf = []
            while i < n and not lines[i].strip().startswith("```"):
                buf.append(lines[i])
                i += 1
            i += 1
            out.append(f"<pre><code>{_md_escape(chr(10).join(buf))}</code></pre>")
            continue
        m = re.match(r"^\s{0,3}(#{1,6})\s+(.*)$", line)
        if m:
            lvl = len(m.group(1))
            out.append(f"<h{lvl}>{_mdtext_inline(m.group(2).strip())}</h{lvl}>")
            i += 1
            continue
        if re.match(r"^\s{0,3}([-*_])(\s*\1){2,}\s*$", line):
            out.append("<hr>")
            i += 1
            continue
        if "|" in line and i + 1 < n and "-" in lines[i + 1] and re.match(r"^\s*\|?[\s:|-]+\|?\s*$", lines[i + 1]):
            header = [c.strip() for c in line.strip().strip("|").split("|")]
            i += 2
            rows = []
            while i < n and lines[i].strip() and "|" in lines[i]:
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            th = "".join(f"<th>{_mdtext_inline(c)}</th>" for c in header)
            trs = "".join("<tr>" + "".join(f"<td>{_mdtext_inline(c)}</td>" for c in r) + "</tr>" for r in rows)
            out.append(f"<table><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table>")
            continue
        if re.match(r"^\s*>", line):
            buf = []
            while i < n and re.match(r"^\s*>", lines[i]):
                buf.append(re.sub(r"^\s*>\s?", "", lines[i]))
                i += 1
            out.append(f"<blockquote>{_mdtext_inline(' '.join(buf))}</blockquote>")
            continue
        if re.match(r"^\s*([-*+])\s+", line):
            buf = []
            while i < n and re.match(r"^\s*([-*+])\s+", lines[i]):
                buf.append(re.sub(r"^\s*([-*+])\s+", "", lines[i]))
                i += 1
            out.append("<ul>" + "".join(f"<li>{_mdtext_inline(x)}</li>" for x in buf) + "</ul>")
            continue
        if re.match(r"^\s*\d+[.)]\s+", line):
            buf = []
            while i < n and re.match(r"^\s*\d+[.)]\s+", lines[i]):
                buf.append(re.sub(r"^\s*\d+[.)]\s+", "", lines[i]))
                i += 1
            out.append("<ol>" + "".join(f"<li>{_mdtext_inline(x)}</li>" for x in buf) + "</ol>")
            continue
        if not line.strip():
            i += 1
            continue
        buf = []
        while (i < n and lines[i].strip() and not lines[i].strip().startswith("```")
               and not re.match(r"^\s*(#{1,6}\s|>|[-*+]\s|\d+[.)]\s)", lines[i])):
            buf.append(lines[i].strip())
            i += 1
        out.append(f"<p>{_mdtext_inline(' '.join(buf))}</p>")
    return "\n".join(out)


@tool(
        {
            "type": "function",
            "function": {
                "name": "pdf_create",
                "description": "把文本或 Markdown 内容生成 PDF 文件（自动嵌入中文字体；支持标题/列表/代码块/表格排版）。长文档请分段生成",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "content": {"type": "string", "description": "PDF 正文（文本或 Markdown），与 source_path 二选一"},
                        "source_path": {"type": "string", "description": "可选：从本地 md/txt 文件读取内容（与 content 二选一）"},
                        "output": {"type": "string", "description": "输出 PDF 绝对路径（须在允许目录内）"},
                        "title": {"type": "string", "description": "可选：文档标题（默认取内容首行）"},
                    },
                    "required": ["output"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='生成 PDF',
    preactivate=(('pdf', '转pdf', 'pdf提取', 'pdf生成', '读pdf'),),
)
def pdf_create(content="", source_path="", output="", title=""):
    """把文本/Markdown 内容生成 PDF（中文字体嵌入；支持标题/列表/代码块/表格；可选封面/页码/目录）。"""
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.platypus import (
            Paragraph,
            Preformatted,
            SimpleDocTemplate,
            Spacer,
            Table,
            TableStyle,
        )
    except ImportError:
        return "未安装 reportlab，请先执行 pip_install reportlab 后重试"
    if not str(output or "").strip():
        return "错误：output 必填"
    if str(content or "").strip() and str(source_path or "").strip():
        return "错误：content 与 source_path 只能二选一"
    if not str(content or "").strip():
        if not str(source_path or "").strip():
            return "错误：content 或 source_path 必填"
        src = permissions.resolve(source_path)
        if not src or not os.path.isfile(src):
            return f"错误：源文件不存在：{source_path}"
        ok, reason = permissions.check_filesystem(src, write=False)
        if not ok:
            return reason
        try:
            with open(src, encoding="utf-8", errors="replace") as f:
                content = f.read(2_000_000)
        except Exception as e:
            return f"错误：读取源文件失败: {e}"
    if not str(content or "").strip():
        return "错误：内容为空"
    out = permissions.resolve(output)
    if not out:
        return "错误：输出路径无效"
    if not out.lower().endswith(".pdf"):
        out += ".pdf"
    ok, reason = permissions.check_filesystem(out, write=True)
    if not ok:
        return reason
    # 优先走 HTML 渲染管线（与 html_to_pdf 同源：中文/图片/分页/矢量一致）；失败再回退 reportlab
    try:
        _c = str(content)
        _h = _c if _c.lstrip().lower().startswith(("<html", "<!doctype")) else _md_to_html(_c)
        _cover = ""
        if str(title or "").strip():
            _cover = ("<section class='wt-page' style='height:250mm;display:flex;flex-direction:column;"
                      "align-items:center;justify-content:center;text-align:center;page-break-after:always'>"
                      f"<h1 style='font-size:34pt;margin:0'>{_mdtext_inline(title)}</h1></section>")
        _doc = ("<!DOCTYPE html><html lang='zh'><head><meta charset='utf-8'><style>"
                ":where(body){font-family:'Microsoft YaHei','PingFang SC',sans-serif;color:#24384f;line-height:1.85}"
                "@page{size:A4;margin:18mm}"
                ":where(h1){font-size:22pt}:where(h2){font-size:17pt}:where(h3){font-size:13pt}"
                ":where(pre){background:#0d1526;color:#c9d8f5;padding:4mm 5mm;border-radius:6px;overflow:auto;font-size:9pt}"
                ":where(code){font-family:Consolas,monospace;background:#f4f8fc;padding:1px 4px;border-radius:3px}"
                ":where(table){border-collapse:collapse;width:100%;font-size:9.5pt}"
                ":where(th,td){border:1px solid #dbe6f0;padding:2.5mm 3mm}:where(thead th){background:#0b1e3a;color:#fff}"
                ":where(blockquote){border-left:4px solid #0ea5e9;background:#f4f8fc;padding:3mm 5mm;margin:4mm 0}"
                "</style></head><body>" + _cover + _h + "</body></html>")
        _r = html_to_pdf(html=_doc, output=out, title=title, footer="第 {n} 页 · 共 {total} 页")
        if isinstance(_r, str) and not _r.startswith("错误"):
            return _r
    except Exception:
        pass
    try:
        import mdparse  # 复用项目自有 Markdown 块解析（无第三方依赖）
    except Exception:
        return "错误：mdparse 不可用"
    try:
        os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
        font = _register_cjk_font()
        mono = "Courier" if font == "Helvetica" else font
        styles = {
            "title": ParagraphStyle("title", fontName=font, fontSize=18, leading=24, spaceAfter=14),
            "h1": ParagraphStyle("h1", fontName=font, fontSize=16, leading=20, spaceBefore=10, spaceAfter=6),
            "h2": ParagraphStyle("h2", fontName=font, fontSize=14, leading=18, spaceBefore=8, spaceAfter=5),
            "h3": ParagraphStyle("h3", fontName=font, fontSize=13, leading=17, spaceBefore=6, spaceAfter=4),
            "h4": ParagraphStyle("h4", fontName=font, fontSize=12, leading=16, spaceBefore=5, spaceAfter=3),
            "h5": ParagraphStyle("h5", fontName=font, fontSize=11, leading=15, spaceBefore=4, spaceAfter=2),
            "h6": ParagraphStyle("h6", fontName=font, fontSize=10, leading=14, spaceBefore=4, spaceAfter=2),
            "body": ParagraphStyle("body", fontName=font, fontSize=10.5, leading=16, spaceAfter=6),
            "code": ParagraphStyle("code", fontName=mono, fontSize=8.5, leading=11.5,
                                   backColor=colors.Color(0.95, 0.95, 0.95), borderPadding=6,
                                   spaceBefore=4, spaceAfter=8),
        }
        flow = []
        # 标题：显式 title 优先；否则取内容首行作为文档元数据标题（PRD 规范）
        doc_title = str(title or "").strip()
        if not doc_title:
            first_line = next((ln.strip() for ln in str(content).splitlines() if ln.strip()), "")
            doc_title = first_line[:200]
        if str(title or "").strip():
            flow.append(Paragraph(_md_inline_html(title), styles["title"]))
        blocks = mdparse.parse_blocks(str(content))
        for blk in blocks:
            kind = blk[0]
            body = blk[1]
            if kind == "code":
                flow.append(Preformatted(body, styles["code"]))
            elif kind == "table":
                rows = _md_table_rows(body)
                if len(rows) >= 2:
                    t = Table(rows, repeatRows=1)
                    t.setStyle(TableStyle([
                        ("FONTNAME", (0, 0), (-1, 0), font),
                        ("FONTNAME", (0, 1), (-1, -1), font),
                        ("FONTSIZE", (0, 0), (-1, -1), 8),
                        ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                        ("BACKGROUND", (0, 0), (-1, 0), colors.Color(0.9, 0.93, 0.97)),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ]))
                    flow.append(t)
                    flow.append(Spacer(1, 8))
            elif kind == "list":
                for ln in str(body).split("\n"):
                    if ln.strip():
                        flow.append(Paragraph("• " + _md_inline_html(ln), styles["body"]))
            elif kind.startswith("h"):
                level = int(kind[1])
                flow.append(Paragraph(_md_inline_html(body), styles[f"h{min(level, 6)}"]))
            else:
                flow.append(Paragraph(_md_inline_html(body), styles["body"]))
        if not flow:
            return "错误：内容未能解析为可排版元素"
        # P1.2：封面页 + 页脚"第 N 页 / 共 M 页" + 可点目录（multiBuild）
        from reportlab.lib.pagesizes import A4 as _A4
        from reportlab.pdfgen import canvas as _rcanvas
        from reportlab.platypus import PageBreak as _PageBreak
        from reportlab.platypus.tableofcontents import TableOfContents as _TOC

        class _NumberedCanvas(_rcanvas.Canvas):
            """两趟画布：末趟把「第 N 页 / 共 M 页」写进页脚，并画页眉标题/底线。"""
            def __init__(self, *args, **kw):
                super().__init__(*args, **kw)
                self._saved = []

            def showPage(self):
                self._saved.append(dict(self.__dict__))
                self._startPage()

            def save(self):
                total = len(self._saved)
                for state in self._saved:
                    self.__dict__.update(state)
                    self._draw_footer(total)
                    super().showPage()
                super().save()

            def _draw_footer(self, total):
                try:
                    self.saveState()
                    self.setFont(font, 8)
                    self.setFillColor(colors.Color(0.45, 0.45, 0.45))
                    pageno = getattr(self, "_pageNumber", 1)
                    self.drawRightString(_A4[0] - 30, 18, f"第 {pageno} 页 / 共 {total} 页")
                    if doc_title and pageno > 1:
                        self.drawString(30, _A4[1] - 24, str(doc_title)[:80])
                    self.setStrokeColor(colors.Color(0.85, 0.85, 0.85))
                    self.setLineWidth(0.5)
                    self.line(30, 22, _A4[0] - 30, 22)
                    self.restoreState()
                except Exception:
                    pass

        class _TocDoc(SimpleDocTemplate):
            """多趟 doc：拦截 H1/H2 段落写入目录，支持可点书签。"""
            def afterFlowable(self, flowable):
                try:
                    if isinstance(flowable, Paragraph):
                        sty = flowable.style.name if flowable.style else ""
                        if sty.startswith("h") and len(sty) == 2 and sty[1].isdigit():
                            lvl = int(sty[1])
                            if lvl <= 2:
                                txt = (flowable.getPlainText() or "").strip()
                                if txt:
                                    self.notify("TOCEntry", (lvl, txt, self.page))
                except Exception:
                    pass

        body_flow = flow  # 纯正文（含已有的 title 段，若显式给了 title 且走封面则去掉重复）
        _use_cover = bool(str(title or "").strip())
        heading_blocks = [b for b in blocks if b[0] in ("h1", "h2")]
        _use_toc = _use_cover and bool(heading_blocks)

        # 组装最终流：封面(可选) → 目录(可选) → 正文
        final_flow = []
        if _use_cover:
            final_flow.append(Spacer(1, _A4[1] * 0.26))
            final_flow.append(Paragraph(_md_inline_html(str(title)), ParagraphStyle(
                "cover", fontName=font, fontSize=26, leading=34, alignment=1, spaceAfter=14)))
            final_flow.append(Paragraph("WhaleTalk 自动生成", ParagraphStyle(
                "coverSub", fontName=font, fontSize=11, alignment=1,
                textColor=colors.Color(0.5, 0.5, 0.5))))
            final_flow.append(_PageBreak())
            # 去掉正文里因显式 title 而插入的重复标题段（保留首个换行）
            if body_flow and isinstance(body_flow[0], Paragraph):
                body_flow = body_flow[1:]
            if _use_toc:
                toc = _TOC()
                toc.levelStyles = [
                    ParagraphStyle("toc1", fontName=font, fontSize=11, leftIndent=0, spaceAfter=2),
                    ParagraphStyle("toc2", fontName=font, fontSize=10, leftIndent=14, spaceAfter=1),
                ]
                final_flow.append(Paragraph("目录", ParagraphStyle(
                    "tocTitle", fontName=font, fontSize=16, spaceAfter=8)))
                final_flow.append(toc)
                final_flow.append(_PageBreak())
        final_flow += body_flow

        _doc = _TocDoc(out, pagesize=A4,
                       leftMargin=54, rightMargin=54, topMargin=54, bottomMargin=64,
                       title=doc_title, author="WhaleTalk")
        if _use_toc:
            _doc.multiBuild(final_flow, canvasmaker=_NumberedCanvas)
        else:
            _doc.build(final_flow, canvasmaker=_NumberedCanvas)
        size = os.path.getsize(out) if os.path.exists(out) else 0
        permissions.audit("pdf_create", out, f"{size} 字节")
        return f"已生成 PDF: {out}（{size / 1024:.1f} KB，中文字体 {'已嵌入' if font != 'Helvetica' else '未找到（可能乱码，请安装中文字体）'}）"
    except Exception as e:
        return f"错误：PDF 生成失败: {e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "pdf_visual_check",
                "description": "PDF 视觉自检：每页渲染缩略 PNG，报页数/文本量并标疑似空白页。空白页与溢出的结论已在统计里，无需逐页看图",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": ".pdf 文件绝对路径"},
                        "out_dir": {"type": "string", "description": "可选：缩略图输出目录（默认在 PDF 同目录建 .pdf_preview）"},
                        "max_pages": {"type": "integer", "description": "可选：最多渲染页数（默认 20，防超大 PDF）"},
                        "dpi": {"type": "integer", "description": "可选：渲染分辨率（默认 90）"},
                    },
                    "required": ["path"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='PDF 预览检查',
    preactivate=(('ppt', 'pptx', '演示文稿', '读ppt'),),
)
def pdf_visual_check(path, out_dir="", max_pages=20, dpi=90):
    """PDF 每页渲染缩略图 + 页数/空白页检测，供 AI 视觉自检排版。"""
    if not str(path or "").strip():
        return "错误：path 必填"
    p = permissions.resolve(path)
    if not p or not os.path.isfile(p):
        return f"错误：文件不存在：{path}"
    ok, reason = permissions.check_filesystem(p, write=False)
    if not ok:
        return reason
    try:
        import pymupdf
    except Exception:
        import fitz as pymupdf
    try:
        max_pages = clamp_int(max_pages or 20, 20, lo=1, hi=100)
        dpi = clamp_int(dpi or 90, 90, lo=30, hi=300)
        # 输出目录
        if str(out_dir or "").strip():
            od = permissions.resolve(out_dir)
            if not od:
                return "错误：输出目录无效"
            okd, rd = permissions.check_filesystem(od, write=True)
            if not okd:
                return rd
        else:
            od = os.path.join(os.path.dirname(p), ".pdf_preview")
        os.makedirs(od, exist_ok=True)
        zoom = dpi / 72.0
        doc = pymupdf.open(p)
        total = doc.page_count
        lines = [f"PDF: {p}（{total} 页）"]
        renders = []
        for i in range(min(total, max_pages)):
            page = doc[i]
            txt = (page.get_text() or "").strip()
            nchar = len(txt)
            # 图片像素是否接近空白(可选：仅文本判断足够)
            blank_hint = nchar < 5
            pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
            fn = os.path.join(od, f"p{i + 1:02d}.png")
            pix.save(fn)
            renders.append(fn)
            flag = "  ⚠ 疑似空白页" if blank_hint else ""
            lines.append(f"第{i + 1}页: {pix.width}x{pix.height}px 文本{nchar}字{flag}")
        doc.close()
        if total > max_pages:
            lines.append(f"… 仅渲染前 {max_pages} 页（共 {total} 页）")
        lines.append(f"缩略图目录: {od}")
        # 供视觉模型逐张查看
        lines.append("如需核对排版，抽查第 1 页与最长页即可（空白页/溢出已由上面的统计标出，无需逐页看图）：")
        lines += [f"  - {f}" for f in renders]
        permissions.audit("pdf_visual_check", p, f"{total} 页→{len(renders)} 图")
        return "\n".join(lines)
    except Exception as e:
        return f"错误：PDF 视觉检查失败: {e}（需已安装 PyMuPDF）"


@tool(
        {
            "type": "function",
            "function": {
                "name": "docx_read",
                "description": "读取 Word .docx 文档为 Markdown 结构（标题层级/段落/列表/表格），支持 offset/max_chars 游标续读；截断时返回 next_offset 与全文存盘路径；旧版 .doc 请用 doc_read/doc_extract",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": ".docx 文件绝对路径"},
                        "max_chars": {"type": "integer", "description": "可选：输出字符上限（不传则用配置 WHALETALK_DOCX_MAX_DEFAULT，默认 50000；0=不限）"},
                        "offset": {"type": "integer", "description": "可选：起始字符偏移（默认 0；按截断提示的 next_offset 续读）"},
                    },
                    "required": ["path"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='读取 Word 文档',
    preactivate=(('word', 'docx', '读word', '读取文档'),),
)
def docx_read(path, max_chars=None, offset=0):
    """读取 Word .docx 为 Markdown 结构（标题/段落/列表/表格，保持文档顺序）。"""
    try:
        from docx import Document
    except ImportError:
        return "未安装 python-docx，请先执行 pip_install python-docx 后重试"
    if not str(path or "").strip():
        return "错误：path 必填"
    ok, reason = permissions.check_filesystem(path, write=False)
    if not ok:
        return reason
    p = permissions.resolve(path)
    if not p or not os.path.isfile(p):
        return f"错误：文件不存在：{path}"
    if p.lower().endswith(".doc"):
        return "错误：暂不支持旧版 .doc 格式，请先用 Word 另存为 .docx 后重试"
    # 输出上限：显式 max_chars 优先（<=0=不限）；未传则用 DOCX_MAX_DEFAULT（<=0=不限）
    _def = DOCX_MAX_DEFAULT if (DOCX_MAX_DEFAULT and DOCX_MAX_DEFAULT > 0) else 0
    if max_chars is None:
        limit = _def
    else:
        try:
            _mc = int(max_chars)
        except (TypeError, ValueError):
            _mc = _def
        limit = _mc if _mc > 0 else 0
    try:
        from docx.table import Table as _Table
        from docx.text.paragraph import Paragraph as _Para

        doc = Document(p)
        parts = []
        img_count = 0
        from docx.oxml.ns import qn as _qn
        for child in doc.element.body.iterchildren():
            tag = child.tag.split("}")[-1]
            if tag == "p":
                para = _Para(child, doc)
                text = para.text.strip()
                # 统计段落内图片（w:drawing）
                drawings = child.findall(".//" + _qn("w:drawing"))
                if drawings:
                    img_count += len(drawings)
                if not text:
                    continue
                style = str(para.style.name or "")
                sl = style.lower()
                if sl.startswith("title"):
                    parts.append("# " + text)
                elif sl.startswith("heading"):
                    try:
                        level = int(style[-1])
                    except (TypeError, ValueError):
                        level = 1
                    parts.append("#" * min(level, 6) + " " + text)
                elif "list bullet" in sl:
                    parts.append("- " + text)
                elif "list number" in sl:
                    parts.append("1. " + text)
                else:
                    parts.append(text)
            elif tag == "tbl":
                table = _Table(child, doc)
                rows = [[c.text.strip() for c in r.cells] for r in table.rows]
                if rows and any(any(c for c in r) for r in rows):
                    parts.append(_table_to_md(rows))
        if not parts:
            return "（文档无可见内容）"
        result = "\n\n".join(parts)
        try:
            start = max(0, int(offset or 0))
        except (TypeError, ValueError):
            start = 0
        if start > len(result):
            start = len(result)
        chunk = result[start:start + limit] if limit and limit > 0 else result[start:]
        end = start + len(chunk)
        if start > 0:
            chunk = f"[续读：第 {start}-{end} 字符 / 共 {len(result)} 字符]\n" + chunk
        if limit and limit > 0 and end < len(result):
            saved = _store_long_text(os.path.basename(p) + ".md", result)
            hint = (
                f"\n[内容较长已截断：共 {len(result)} 字符，已返回 {start}-{end}；"
                f"next_offset={end}"
            )
            if saved:
                hint += f"；全文已存盘：{saved}（可用 read_file 按行分段读取）"
            hint += "]"
            chunk += hint
        if img_count:
            chunk += f"\n\n[图片: 共 {img_count} 张（占位标注，未提取图片本身）]"
        return chunk
    except Exception as e:
        return f"错误：Word 读取失败: {e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "docx_edit",
                "description": "就地编辑 .docx：replace=全文查找替换；insert=在含 anchor 的段落后插入新段落(可带 **加粗** 行内)；append=文末追加。保留段落样式",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": ".docx 文件绝对路径"},
                        "action": {"type": "string", "description": "replace / insert / append"},
                        "find": {"type": "string", "description": "replace 必填：要查找的文本（匹配含该文本的段落）"},
                        "replace": {"type": "string", "description": "replace 必填：替换为的文本"},
                        "anchor": {"type": "string", "description": "insert 必填：在其后插入的锚点文本"},
                        "text": {"type": "string", "description": "insert/append 必填：要插入/追加的文本（支持 **加粗** 等行内语法）"},
                    },
                    "required": ["path", "action"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='编辑 Word',
    preactivate=(('word', 'docx', '读word', '读取文档'),),
)
def docx_edit(path, action="", find="", replace="", anchor="", text=""):
    """就地编辑 .docx：replace 查找替换 / insert 段后插入 / append 末尾追加。保留段落样式。"""
    try:
        from docx import Document
    except ImportError:
        return "未安装 python-docx，请先执行 pip_install python-docx 后重试"
    if not str(path or "").strip():
        return "错误：path 必填"
    if action not in ("replace", "insert", "append"):
        return "错误：action 仅支持 replace / insert / append"
    p = permissions.resolve(path)
    if not p or not os.path.isfile(p):
        return f"错误：文件不存在：{path}"
    if not p.lower().endswith(".docx"):
        return "错误：仅支持 .docx"
    ok, reason = permissions.check_filesystem(p, write=True)
    if not ok:
        return reason
    try:
        # 备份
        try:
            shutil.copy2(p, p + ".bak")
        except Exception:
            pass
        doc = Document(p)
        # 收集所有段落（正文 + 表格单元格），统一做替换
        all_paras = list(doc.paragraphs)
        for t in doc.tables:
            for row in t.rows:
                for cell in row.cells:
                    all_paras.extend(cell.paragraphs)
        if action == "replace":
            if not str(find or "").strip() or not str(replace or "").strip():
                return "错误：replace 需要 find 与 replace"
            hits = 0
            for para in all_paras:
                full = "".join(run.text for run in para.runs)
                if str(find) in full:
                    new_text = _sanitize_xml_text(full.replace(str(find), str(replace)))
                    # 清除原有 runs，重建（保留段落样式）
                    for run in list(para.runs):
                        run._r.getparent().remove(run._r)
                    _md_inline_to_runs(para, new_text)
                    hits += 1
            if hits == 0:
                return f"未找到包含「{find}」的段落"
            doc.save(p)
            permissions.audit("docx_edit", p, f"replace {hits} 处")
            return (
                f"已替换 {hits} 处「{find}」→「{replace}」（原文件已备份 .bak）"
                f"\n[docx_check] {_docx_check_summary(p)}"
            )
        elif action == "insert":
            if not str(anchor or "").strip() or not str(text or "").strip():
                return "错误：insert 需要 anchor 与 text"
            target = None
            for para in all_paras:
                if str(anchor) in "".join(r.text for r in para.runs):
                    target = para
                    break
            if target is None:
                return f"未找到锚点段落（含「{anchor}」）"
            # python-docx 无 insert_after；用 XML 在 target 之后插入**克隆了段落属性**的段落
            import copy as _copy
            from docx.oxml.ns import qn as _qn2
            from docx.text.paragraph import Paragraph as _Para2
            new_el = target._p.makeelement(_qn2("w:p"), {})
            _tgt_pPr = target._p.find(_qn2("w:pPr"))
            if _tgt_pPr is not None:
                new_el.append(_copy.deepcopy(_tgt_pPr))  # 继承样式/对齐/缩进
            target._p.addnext(new_el)
            new_para = _Para2(new_el, doc)
            _md_inline_to_runs(new_para, _sanitize_xml_text(str(text)))
            doc.save(p)
            permissions.audit("docx_edit", p, "insert after anchor")
            return (
                f"已在「{anchor}」段后插入段落（原文件已备份 .bak）"
                f"\n[docx_check] {_docx_check_summary(p)}"
            )
        else:  # append
            if not str(text or "").strip():
                return "错误：append 需要 text"
            para = doc.add_paragraph()
            _md_inline_to_runs(para, _sanitize_xml_text(str(text)))
            doc.save(p)
            permissions.audit("docx_edit", p, "append")
            return (
                "已在文档末尾追加段落（原文件已备份 .bak）"
                f"\n[docx_check] {_docx_check_summary(p)}"
            )
    except Exception as e:
        return f"错误：Word 编辑失败: {e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "pptx_read",
                "description": "提取 PowerPoint .pptx 每页幻灯片的标题、正文要点与演讲者备注；图片以占位标注",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": ".pptx 文件绝对路径"},
                        "include_notes": {"type": "boolean", "description": "可选：是否包含演讲者备注（默认 true）"},
                    },
                    "required": ["path"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='读取 PPT',
    preactivate=(('ppt', 'pptx', '演示文稿', '读ppt'),),
)
def pptx_read(path, include_notes=True):
    """提取 PowerPoint 每页幻灯片的标题、正文要点与备注；图片占位标注。"""
    try:
        from pptx import Presentation
    except ImportError:
        return "未安装 python-pptx，请先执行 pip_install python-pptx 后重试"
    if not str(path or "").strip():
        return "错误：path 必填"
    ok, reason = permissions.check_filesystem(path, write=False)
    if not ok:
        return reason
    p = permissions.resolve(path)
    if not p or not os.path.isfile(p):
        return f"错误：文件不存在：{path}"
    if p.lower().endswith(".ppt"):
        return "错误：暂不支持旧版 .ppt 格式，请先用 PowerPoint 另存为 .pptx 后重试"
    try:
        prs = Presentation(p)
        out = [f"幻灯片数: {len(prs.slides)}"]

        def _walk_shapes(shapes, title_holder, body_lines, img_count, table_count, depth=0):
            """递归遍历形状（组合形状 GROUP 内文本/图片不丢），深度上限防畸形文件死循环。"""
            if depth > 10:
                return
            for shape in shapes:
                is_title_ph = (
                    getattr(shape, "is_placeholder", False)
                    and shape.placeholder_format.idx == 0
                    and shape.has_text_frame
                )
                if is_title_ph:
                    t = shape.text_frame.text.strip()
                    if t and not title_holder[0]:
                        title_holder[0] = t
                    continue
                if shape.shape_type == 6:  # MSO_SHAPE_TYPE.GROUP
                    if hasattr(shape, "shapes"):
                        _walk_shapes(shape.shapes, title_holder, body_lines, img_count, table_count, depth + 1)
                elif shape.has_text_frame:
                    t = shape.text_frame.text.strip()
                    if t:
                        body_lines.extend(ln for ln in t.splitlines() if ln.strip())
                elif getattr(shape, "has_table", False):
                    table_count[0] += 1
                    rows = [[c.text.strip() for c in row.cells] for row in shape.table.rows]
                    if rows:
                        body_lines.append(f"[表格 {table_count[0]}]")
                        body_lines.append(_table_to_md(rows))
                elif shape.shape_type == 13:  # MSO_SHAPE_TYPE.PICTURE
                    img_count[0] += 1

        for idx, slide in enumerate(prs.slides, 1):
            out.append(f"\n--- 第{idx}页 ---")
            title_holder = [None]
            body_lines = []
            img_count = [0]
            table_count = [0]
            _walk_shapes(slide.shapes, title_holder, body_lines, img_count, table_count)
            if title_holder[0]:
                out.append(f"标题: {title_holder[0]}")
            if body_lines:
                _bl = body_lines[:PPTX_MAX_PAGE_BODY] if (PPTX_MAX_PAGE_BODY and PPTX_MAX_PAGE_BODY > 0) else body_lines
                out.append("\n".join("- " + ln for ln in _bl))
            elif not title_holder[0]:
                out.append("（本页无文本）")
            if img_count[0]:
                out.append(f"[图片占位: {img_count[0]} 张]")
            if include_notes and slide.has_notes_slide:
                try:
                    nt = slide.notes_slide.notes_text_frame.text.strip()
                    if nt:
                        _nt = nt[:PPTX_MAX_NOTES] if (PPTX_MAX_NOTES and PPTX_MAX_NOTES > 0) else nt
                        out.append(f"备注: {_nt}")
                except Exception:
                    pass
        result = "\n".join(out)
        # S14：全局输出上限（此前 pptx_read 无总长截断，超长 PPT 会整篇灌入上下文）
        if over_limit(len(result), PPTX_MAX_DEFAULT):
            result = result[:PPTX_MAX_DEFAULT] + f"\n[内容较长已截断前 {PPTX_MAX_DEFAULT} 字符]"
        return result
    except Exception as e:
        return f"错误：PPT 读取失败: {e}"


# ── S6: PPT 生成（补齐"只能读、不能生成"的最大空白）──────────────────
# 用 python-pptx 从结构化 slides 或 markdown 大纲生成 .pptx。
# 主题 = 标题/正文配色预设；模板 = 复用已有 .pptx 的母版/版式（保留品牌）。
# 中文字体：仅设 run.font.name 对中文无效，必须同时写 XML rPr 的 latin/ea 字体。
# P1：PPT 主题默认内嵌兜底；运行时可被 assets/templates/ppt_themes.json 扩展/覆盖
# （新增键即新增主题，无需改代码）。加载见 _load_ppt_themes()。
_PPTX_THEMES_FALLBACK = {
    "default": {"accent": "2B4C7E", "body": "333333"},
    "ocean": {"accent": "155E95", "body": "1F3B4D"},
    "dark": {"accent": "1F2430", "body": "EDEDED", "invert": True},
    "forest": {"accent": "2F5233", "body": "2C3A2C"},
}


def _load_ppt_themes():
    """合并 assets/templates/ppt_themes.json（可扩展）到内嵌兜底主题表。"""
    merged = {k: dict(v) for k, v in _PPTX_THEMES_FALLBACK.items()}
    try:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        path = os.path.join(base, "assets", "templates", "ppt_themes.json")
        if os.path.isfile(path):
            import json as _json
            with open(path, encoding="utf-8") as f:
                ext = _json.load(f)
            for k, v in (ext or {}).items():
                if isinstance(v, dict) and not k.startswith("_"):
                    merged[str(k)] = dict(v)
    except Exception:
        pass
    return merged


_PPTX_THEMES = _load_ppt_themes()


def _pptx_cjk_run(run):
    """为 python-pptx run 设置中日韩字体：latin + ea 都需写，否则中文走默认字体。"""
    try:
        from pptx.oxml.ns import qn
    except Exception:
        return
    try:
        rPr = run._r.get_or_add_rPr()
        ea = rPr.find(qn("a:ea"))
        if ea is None:
            ea = rPr.makeelement(qn("a:ea"), {})
            rPr.append(ea)
        ea.set("typeface", "Microsoft YaHei")
        # latin 交给 python-pptx 的 font.name（同时设 latin typeface 以防未设）
        lat = rPr.find(qn("a:latin"))
        if lat is None:
            lat = rPr.makeelement(qn("a:latin"), {})
            rPr.append(lat)
        lat.set("typeface", "Arial")
    except Exception:
        pass


def _pptx_clean_inline(text):
    """清洗单行 markdown 行内标记 → 幻灯片纯文本要点。
    处理 **加粗**、*斜体*、`代码`、[文字](url)、![alt](url)（图保留 alt 作占位说明）、
    残留的 ##/— 等，避免把字面 md 标记写进幻灯片。"""
    t = str(text or "")
    t = t.replace("**", "").replace("__", "")
    # ![alt](url) 图占位 → 保留 alt 说明，去掉 URL 与 ![] 语法
    import re as _re
    t = _re.sub(r"!\[([^\]]*)\]\([^)]*\)", lambda m: (m.group(1).strip() or "图片"), t)
    t = _re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)  # [文字](url) → 文字
    t = _re.sub(r"`([^`]*)`", r"\1", t)              # `code` → code
    t = _re.sub(r"(\*|_)([^*_]+)\1", r"\2", t)        # *斜体* / _斜体_
    t = _re.sub(r"^#{1,6}\s*", "", t)                # 行首标题 #
    t = _re.sub(r"^\s*[-*+]\s+", "", t)              # 行首无序列表
    t = _re.sub(r"^\s*\d+[.)]\s+", "", t)             # 行首有序列表
    t = _re.sub(r"^\s*>+\s?", "", t)                  # 引用
    t = t.strip()
    return t


_IMG_PLACEHOLDER_RE = None  # 惰性构建

def _pptx_image_placeholder_label(line):
    """识别一行是否为图片占位标注，返回说明文字；非占位行返回 None。
    支持形态：`[图片：机器正面]`、`[图片: xx]`、`（图片：xx）`、`图片：xx`、`![xx](url)`、
    `[图]`/`[示意图]` 等。这些行不再写进正文，改为画真实占位框。"""
    global _IMG_PLACEHOLDER_RE
    s = str(line or "").strip()
    if not s:
        return None
    if _IMG_PLACEHOLDER_RE is None:
        import re as _r
        _IMG_PLACEHOLDER_RE = _r.compile(
            r"^\s*(?:\[(?:图片|图|配图|示意图|插图|照片|示例图)\s*[:：]?\s*([^\]]*)\]|"
            r"(?:图片|图|配图|示意图|插图|照片)[：:]\s*([^\n]+)|"
            r"!\[([^\]]*)\]\([^)]*\)|"
            r"\[(?:图片|图|配图|示意图|插图|照片)\])\s*$"
        )
    m = _IMG_PLACEHOLDER_RE.match(s)
    if not m:
        return None
    # 取非空捕获组
    label = next((g for g in m.groups() if g and g.strip()), "")
    return label.strip() or "图片"


def _add_image_placeholder_boxes(slide, labels, body_top_in):
    """在幻灯片底部画一组虚线圆角占位框 + 居中说明（图片位置预留的可见呈现）。
    body_top_in：正文区域顶端英寸（从正文下方开始排框）。"""
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Inches as _In
    from pptx.util import Pt as _Pt
    try:
        labels = [x for x in labels if x]
        if not labels:
            return
        left, width = 0.55, 9.0
        top = max(body_top_in + 0.15, 1.35)
        box_h = 1.15
        if len(labels) > 1:
            # 多图占位：并排两列
            box_h = 0.95
        accent = "9BB7D4"
        for i, lab in enumerate(labels):
            row = i // 2
            col = i % 2
            if len(labels) == 1:
                x, w = left, width
            else:
                w = (width - 0.3) / 2
                x = left + col * (w + 0.3)
            y = top + row * (box_h + 0.18)
            # 若超出可用高度则截断（最多排到页底）
            if y + box_h > 5.6:
                break
            try:
                shp = slide.shapes.add_shape(
                    MSO_SHAPE.ROUNDED_RECTANGLE, _In(x), _In(y), _In(w), _In(box_h))
                shp.fill.solid()
                shp.fill.fore_color.rgb = RGBColor(0xF4, 0xF8, 0xFC)
                shp.line.color.rgb = RGBColor.from_string(accent)
                shp.line.width = _Pt(1.25)
                # 虚线
                try:
                    shp.line.dash_style = 2  # MSO_LINE_DASH_STYLE.DASH
                except Exception:
                    pass
                tf = shp.text_frame
                tf.word_wrap = True
                tf.margin_top = _Pt(4); tf.margin_bottom = _Pt(4)
                from pptx.enum.text import PP_ALIGN as _A
                p = tf.paragraphs[0]
                p.alignment = _A.CENTER
                r = p.add_run()
                r.text = f"🖼 图片占位：{lab}"
                r.font.size = _Pt(12)
                r.font.color.rgb = RGBColor.from_string("6B7A90")
                _pptx_cjk_run(r)
                # 居中纵向
                try:
                    from pptx.oxml.ns import qn as _qn
                    tf.paragraphs[0].alignment = _A.CENTER
                    bodyPr = tf._txBody.find(_qn("a:bodyPr"))
                    if bodyPr is not None:
                        bodyPr.set("anchor", "ctr")
                except Exception:
                    pass
            except Exception:
                pass
    except Exception:
        pass


def _pptx_text_frame_slides_body(tf, lines, body_color):
    """把 body 行写入文本占位符；以缩进表达层级（- 子项 / -- 孙项）。
    每行先做 markdown 行内清洗，避免字面 md 标记（##/**/[..]）写进幻灯片。"""
    from pptx.util import Pt
    body_color = body_color or "333333"
    first = True
    for ln in lines:
        if not str(ln).strip():
            continue
        raw = str(ln)
        indent = 0
        while raw.startswith(("  ", "\t")):
            raw = raw[1:].lstrip(" ")
            indent += 1
        # 去掉列表符号后提取层级；若开头是 # 标题或图占位则 indent=0 当主点
        cleaned = _pptx_clean_inline(raw)
        if not cleaned:
            continue
        # 以首行是否图片占位/无列表符判断是否为子层级（保持既有 2 空格缩进语义）
        if cleaned.startswith(("[图片", "（图片", "图片：")):
            indent = 0  # 图片占位作为页内独立标注，顶格
        p = tf.paragraphs[0] if first else tf.add_paragraph()
        first = False
        p.level = min(indent, 4)
        try:
            p.font.size = Pt(18 if indent == 0 else 15)
            if body_color:
                p.font.color.rgb = _pptx_rgb(body_color)
        except Exception:
            pass
        r = p.add_run()
        r.text = cleaned
        _pptx_cjk_run(r)


def _pptx_rgb(hexcolor):
    from pptx.dml.color import RGBColor
    return RGBColor.from_string(str(hexcolor or "333333").lstrip("#"))


def _pptx_img_cover(src, dst_w_in, dst_h_in, out_cache):
    """把本地图按"cover 铺满"裁剪成目标宽高比，返回裁剪后缓存路径（或原路径若本就接近）。
    用 Pillow 做 cover 裁切（居中），消除水印/留白导致的比例失配。返回 None 表示失败。"""
    try:
        from PIL import Image
    except Exception:
        return None
    try:
        import hashlib
        src = str(src)
        if not os.path.isfile(src):
            return None
        im = Image.open(src)
        im.load()
        # 目标像素比例（按 ~150 DPI 估算，足够预览）
        target_ratio = (float(dst_w_in) or 5.0) / (float(dst_h_in) or 3.0)
        w, h = im.size
        cur_ratio = w / h
        # 若原图比例接近目标(±15%)则直接用原图（避免无谓重裁失真）
        if 0.85 <= cur_ratio / target_ratio <= 1.18:
            return src
        # cover：以目标比例裁取中间区域
        if cur_ratio > target_ratio:  # 图太宽 → 裁左右
            nw = int(h * target_ratio)
            x0 = (w - nw) // 2
            box = (x0, 0, x0 + nw, h)
        else:  # 图太高 → 裁上下
            nh = int(w / target_ratio)
            y0 = (h - nh) // 2
            box = (0, y0, w, y0 + nh)
        cropped = im.crop(box)
        # 缓存到 webui 同层临时目录（不落工作区），避免每次重裁
        os.makedirs(out_cache, exist_ok=True)
        key = hashlib.md5((src + str(box)).encode("utf-8")).hexdigest()[:12]
        out_p = os.path.join(out_cache, f"crop_{key}.png")
        if not os.path.isfile(out_p):
            cropped.save(out_p, "PNG")
        return out_p
    except Exception:
        return src


def _pptx_add_picture(slide, path, left_in, top_in, width_in=None, height_in=None,
                      cover=None, caption="", accent_hex=None):
    """往 slide 加一张图（可选 cover 居中裁剪铺满 + 底部图注）。返回 True/False。"""
    from pptx.util import Inches as _In
    from pptx.util import Pt as _Pt
    try:
        use_path = path
        if cover:
            cw = width_in or 5.0
            ch = height_in or (cw / 1.6)
            out_cache = os.path.join(os.path.dirname(path) or ".", ".wt_ppt_crop")
            cropped = _pptx_img_cover(path, cw, ch, out_cache)
            if cropped:
                use_path = cropped
        slide.shapes.add_picture(use_path, _In(left_in), _In(top_in),
                                 width=_In(width_in) if width_in else None,
                                 height=_In(height_in) if (height_in and not width_in) else None)
        if caption:
            from pptx.enum.text import PP_ALIGN as _A
            tb = slide.shapes.add_textbox(_In(left_in), _In((top_in or 0) + (height_in or 2) - 0.32),
                                          _In(width_in or 5), _In(0.3))
            tf = tb.text_frame
            tf.word_wrap = True
            p = tf.paragraphs[0]
            p.alignment = _A.CENTER
            r = p.add_run()
            r.text = str(caption)
            r.font.size = _Pt(10)
            if accent_hex:
                r.font.color.rgb = _pptx_rgb(accent_hex)
            _pptx_cjk_run(r)
        return True
    except Exception:
        return False


@tool(
        {
            "type": "function",
            "function": {
                "name": "pptx_create",
                "description": "生成 .pptx。每页可含 title/body(md)/bullets/table/image(本地图,cover 裁铺)/notes；支持 cover_image 封面背景、outline 传 markdown(#分页)、中文字体自动嵌入",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "输出 .pptx 绝对路径（须在允许目录内）"},
                        "slides": {"type": "array", "items": {}, "description": "页面数组：每页 {title, body或bullets, notes?, table?, image?(路径字符串或[{path,left?,top?,width?,height?,cover?,caption?}]数组)}"},
                        "outline": {"type": "string", "description": "可选：markdown 大纲，一级标题(#)分页"},
                        "theme": {"type": "string", "description": "可选：default/ocean/dark/forest/slate/warm/grape"},
                        "title": {"type": "string", "description": "可选：演示标题（生成首页标题页）"},
                        "cover_image": {"type": "string", "description": "可选：封面全幅背景图（本地路径，自动居中裁铺+压暗叠标题）"},
                        "cover_subtitle": {"type": "string", "description": "可选：封面副标题"},
                        "template": {"type": "string", "description": "可选：作为母版的 .pptx 绝对路径"},
                    },
                    "required": ["path"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='生成 PPT',
    preactivate=(('ppt', 'pptx', '演示文稿', '读ppt'),),
)
def pptx_create(path, slides=None, outline="", theme="default", title="", cover_image="",
                cover_subtitle="", template=""):
    """生成 PPT .pptx：slides 数组或 markdown outline；可选 theme/封面大图/template。"""
    try:
        from pptx import Presentation
    except ImportError:
        return "未安装 python-pptx，请先执行 pip_install python-pptx 后重试"
    if not str(path or "").strip():
        return "错误：path 必填"
    if slides is not None and outline:
        return "错误：slides 与 outline 只能二选一"
    if slides is None and not str(outline or "").strip():
        return "错误：slides 或 outline 必填"
    p = permissions.resolve(path)
    if not p:
        return "错误：输出路径无效"
    if not p.lower().endswith(".pptx"):
        p += ".pptx"
    ok, reason = permissions.check_filesystem(p, write=True)
    if not ok:
        return reason
    tpl = ""
    if str(template or "").strip():
        tpl = permissions.resolve(template)
        if not tpl or not os.path.isfile(tpl):
            return f"错误：模板文件不存在：{template}"
    theme = str(theme or "default").strip().lower()
    th = _PPTX_THEMES.get(theme, _PPTX_THEMES["default"])
    try:
        # 解析页面数据
        if isinstance(slides, list) and slides:
            pages = slides
        elif str(outline or "").strip():
            pages = _parse_outline_to_slides(outline)
        else:
            return "错误：slides 为空"
        if not pages:
            return "错误：无有效页面内容"
        # 打开或新建演示
        if tpl:
            prs = Presentation(tpl)
        else:
            prs = Presentation()
            # python-pptx 默认 4:3（10×7.5in），而本工具所有版式坐标按 16:9 设计——
            # 必须显式设 13.333×7.5in，否则封面/右侧配图/表格越出画布被裁剪。
            from pptx.util import Inches as _Inches
            prs.slide_width = _Inches(13.333)
            prs.slide_height = _Inches(7.5)
        # 标题页
        need_cover = bool(str(title or "").strip())
        if need_cover:
            _add_title_slide(prs, title, th, cover_image=str(cover_image or "").strip(),
                             cover_subtitle=str(cover_subtitle or "").strip())
        # 内容页
        added = 0
        for i, page in enumerate(pages):
            if isinstance(page, dict):
                _add_content_slide(prs, page, th)
                added += 1
            else:
                _add_content_slide(prs, {"title": f"第{i + 1}页", "body": str(page)}, th)
        if added == 0 and not need_cover:
            return "错误：未能生成任何内容页"
        os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
        prs.save(p)
        size = os.path.getsize(p)
        permissions.audit("pptx_create", p, f"{len(pages)} 页 {size} 字节")
        return f"已生成 PPT: {p}（{len(pages) + (1 if need_cover else 0)} 页，{size / 1024:.1f} KB）"
    except Exception as e:
        return f"错误：PPT 生成失败: {e}"


def _parse_outline_to_slides(outline):
    """markdown 大纲 → 页面：一级标题(#)开新页，其下正文为该页要点；支持 ### 作为子主题。"""
    pages = []
    cur = None
    for ln in str(outline).splitlines():
        s = ln.rstrip()
        if not s.strip():
            continue
        if s.startswith("## "):
            pages.append(cur)
            cur = {"title": s[3:].strip(), "bullets": []}
        elif s.startswith("### ") and cur is not None:
            cur["bullets"].append("  - " + s[4:].strip())
        elif s.startswith("# "):
            if cur is not None:
                pages.append(cur)
            cur = {"title": s[2:].strip(), "bullets": []}
        else:
            body = s.lstrip("- ").strip()
            if cur is None:
                cur = {"title": "概述", "bullets": []}
            if body:
                cur["bullets"].append(s)
    if cur is not None:
        pages.append(cur)
    return [pg for pg in pages if pg]


def _add_title_slide(prs, title, th, cover_image="", cover_subtitle=""):
    from pptx.dml.color import RGBColor
    from pptx.enum.text import PP_ALIGN as _A
    from pptx.util import Inches as _In
    from pptx.util import Pt as _Pt
    slide = prs.slides.add_slide(prs.slide_layouts[6])  # 全空白，自己排版
    # 背景底色（防透明白）
    bg = slide.shapes.add_shape(1, _In(0), _In(0), _In(13.33), _In(7.5))  # 1=rect
    bg.fill.solid()
    bg.fill.fore_color.rgb = _pptx_rgb(th.get("accent", "2B4C7E"))
    bg.line.fill.background()
    bg.shadow.inherit = False
    if cover_image:
        # 全幅背景图（cover 裁铺）
        _pptx_add_picture(slide, cover_image, 0, 0, width_in=13.33, height_in=7.5, cover=True)
        # 压暗遮罩（半透明深色），让标题可读
        try:
            ov = slide.shapes.add_shape(1, _In(0), _In(0), _In(13.33), _In(7.5))
            ov.fill.solid()
            from pptx.oxml.ns import qn as _qn
            srgb = ov.fill.fore_color._xFill.find(_qn("a:srgbClr"))
            alpha = srgb.makeelement(_qn("a:alpha"), {})
            alpha.set("val", "52000")  # ~32% 不透明（68%透明压暗）
            srgb.append(alpha)
            ov.line.fill.background()
            ov.shadow.inherit = False
        except Exception:
            pass
    # 标题（居中，白字，偏下）
    _c = str(th.get("accent2") or "00A8A8") if not cover_image else "FFFFFF"
    tb = slide.shapes.add_textbox(_In(0.8), _In(2.6), _In(11.7), _In(1.6))
    tf = tb.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.alignment = _A.CENTER
    r = p.add_run(); r.text = str(title)
    r.font.size = _Pt(46); r.font.bold = True
    r.font.color.rgb = RGBColor.from_string("FFFFFF")
    _pptx_cjk_run(r)
    if cover_subtitle:
        tb2 = slide.shapes.add_textbox(_In(0.8), _In(4.15), _In(11.7), _In(0.7))
        tf2 = tb2.text_frame; tf2.word_wrap = True
        p2 = tf2.paragraphs[0]; p2.alignment = _A.CENTER
        r2 = p2.add_run(); r2.text = str(cover_subtitle)
        r2.font.size = _Pt(18); r2.font.color.rgb = RGBColor.from_string("D7E4F0")
        _pptx_cjk_run(r2)
    # 顶部小字品牌条
    try:
        tag = slide.shapes.add_textbox(_In(0.8), _In(0.5), _In(6), _In(0.4))
        tr = tag.text_frame.paragraphs[0].add_run()
        tr.text = "WhaleTalk 智能演示"
        tr.font.size = _Pt(12)
        tr.font.color.rgb = RGBColor.from_string("CFE3F5" if cover_image else "EAF2FA")
        _pptx_cjk_run(tr)
    except Exception:
        pass


def _add_content_slide(prs, page, th):
    body = None
    # body 来源：bullets 数组或 body 字符串（每行一要点）
    raw_lines = []
    if page.get("bullets"):
        raw_lines = [str(b) for b in page["bullets"] if str(b).strip()]
    elif page.get("body"):
        raw_lines = [ln for ln in str(page["body"]).splitlines() if ln.strip()]
    # 拆出图片占位行（画真实占位框）与正文行
    lines = []
    img_labels = []
    for _ln in raw_lines:
        _lab = _pptx_image_placeholder_label(_ln)
        if _lab:
            img_labels.append(_lab)
        elif str(_ln).strip():
            lines.append(_ln)
    has_table = isinstance(page.get("table"), dict) and page["table"].get("rows")
    # image：兼容单路径字符串，也支持数组 [{path,left,top,width,height,cover,caption}]
    raw_img = page.get("image")
    photos = []
    if isinstance(raw_img, str):
        ip = str(raw_img).strip()
        if ip and os.path.isfile(permissions.resolve(ip) or ip):
            photos.append({"path": permissions.resolve(ip) or ip})
    elif isinstance(raw_img, list):
        for it in raw_img:
            if isinstance(it, str):
                p2 = str(it).strip()
                if p2 and os.path.isfile(permissions.resolve(p2) or p2):
                    photos.append({"path": permissions.resolve(p2) or p2})
            elif isinstance(it, dict) and it.get("path"):
                p3 = permissions.resolve(str(it["path"]).strip()) or str(it["path"]).strip()
                if os.path.isfile(p3):
                    ph = dict(it)
                    ph["path"] = p3
                    photos.append(ph)
    has_image = bool(photos)
    # 有真实图片则不再画占位框
    if has_image:
        img_labels = []
    # 版式选择：含表格优先用 Title+Content（可腾出下方空间），否则也尽量用 content
    try:
        layout = prs.slide_layouts[1]  # Title and Content
    except Exception:
        layout = prs.slide_layouts[5]  # Title Only
    slide = prs.slides.add_slide(layout)
    title_set = False
    for ph in slide.placeholders:
        idx = ph.placeholder_format.idx
        if idx == 0 and page.get("title"):
            ph.text = str(page["title"])
            title_set = True
            for para in ph.text_frame.paragraphs:
                for run in para.runs:
                    _pptx_cjk_run(run)
                    try:
                        run.font.bold = True
                        run.font.color.rgb = _pptx_rgb(th.get("accent", "2B4C7E"))
                    except Exception:
                        pass
        elif idx == 1 and hasattr(ph, "text_frame"):
            body = ph
    if not title_set and page.get("title"):
        # 无标题占位符的版式：用文本框补
        from pptx.util import Inches
        from pptx.util import Pt as _Pt
        tb = slide.shapes.add_textbox(Inches(0.4), Inches(0.2), Inches(9), Inches(0.7))
        tb.text = str(page["title"])
        for para in tb.text_frame.paragraphs:
            for run in para.runs:
                run.font.bold = True
                run.font.size = _Pt(28)
                _pptx_cjk_run(run)
    # 写入正文 / 表格 / 图片
    if has_table:
        _write_slide_table(slide, page["table"], th, body)
        if lines and body is not None:
            _pptx_text_frame_slides_body(body.text_frame, lines, th.get("body", "333333"))
    elif has_image:
        # 多图：每张按 {path,left,top,width,height,cover,caption} 摆放；无坐标则网格排布
        n = len(photos)
        if n == 1 and photos[0].get("left") is None:
            # 单图默认放右侧 5×3.2
            ph = photos[0]
            cover = ph.get("cover", True)
            _pptx_add_picture(slide, ph["path"], 7.1, 1.7, width_in=5.0, height_in=3.2,
                              cover=cover, caption=ph.get("caption", ""),
                              accent_hex=th.get("accent"))
        else:
            # 多图：左侧正文在上，下方 2~3 列图片卡片
            if lines and body is not None:
                _pptx_text_frame_slides_body(body.text_frame, lines[:4], th.get("body", "333333"))
            per_row = 2 if n > 2 else n
            cw, ch = 4.1, 2.6
            for idx, ph in enumerate(photos):
                row, col = divmod(idx, per_row)
                # 若指定了坐标则用之
                if ph.get("left") is not None:
                    _pptx_add_picture(slide, ph["path"], float(ph["left"]), float(ph.get("top") or 1.4),
                                      width_in=float(ph.get("width")) if ph.get("width") else None,
                                      height_in=float(ph.get("height")) if ph.get("height") else None,
                                      cover=bool(ph.get("cover", True)),
                                      caption=ph.get("caption", ""), accent_hex=th.get("accent"))
                    continue
                lx = 0.5 + col * (cw + 0.15)
                ty = 1.35 + row * (ch + 0.45)
                _pptx_add_picture(slide, ph["path"], lx, ty, width_in=cw, height_in=ch,
                                  cover=True, caption=ph.get("caption", ""),
                                  accent_hex=th.get("accent"))
            if not any((p.get("left") is not None) for p in photos):
                # 图片卡占用下方，清空默认正文占位避免重叠
                pass
    elif lines:
        if body is not None:
            _pptx_text_frame_slides_body(body.text_frame, lines, th.get("body", "333333"))
        else:
            # 无正文占位符：加一个文本框（例如 title-only 版式）
            try:
                from pptx.util import Inches as _In2
                tb2 = slide.shapes.add_textbox(_In2(0.4), _In2(1.2), _In2(9), _In2(5))
                _pptx_text_frame_slides_body(tb2.text_frame, lines, th.get("body", "333333"))
            except Exception:
                pass
    # 图片占位：把 [图片：说明] 标注画成虚线占位框（真实图片位置预留的可见呈现）
    if img_labels and not has_image and not has_table:
        # 正文行数估算占位框起始高度（约每行 0.32 英寸，标题下 0.9 起）
        est = 1.0 + len(lines) * 0.34
        _add_image_placeholder_boxes(slide, img_labels, body_top_in=max(est, 1.2))
    # 备注
    if page.get("notes"):
        try:
            slide.notes_slide.notes_text_frame.text = str(page["notes"])[:1000]
        except Exception:
            pass


def _write_slide_table(slide, table_spec, th, body_ph):
    from pptx.util import Inches as _In
    from pptx.util import Pt as _Pt
    headers = list(table_spec.get("headers") or [])
    rows = table_spec.get("rows") or []
    if headers and rows:
        data = [headers] + [[str(c) for c in r] for r in rows]
    else:
        data = [[str(c) for c in r] for r in rows] or [[]]
    nrow = len(data)
    ncol = max((len(r) for r in data), default=1)
    try:
        gt = slide.shapes.add_table(nrow, ncol, _In(0.5), _In(1.4), _In(9), _In(0.4 + 0.4 * nrow)).table
        for i, r in enumerate(data):
            for j in range(ncol):
                cell = gt.cell(i, j)
                cell.text = r[j] if j < len(r) else ""
                for para in cell.text_frame.paragraphs:
                    for run in para.runs:
                        _pptx_cjk_run(run)
                        try:
                            run.font.size = _Pt(12)
                            if i == 0:
                                run.font.bold = True
                                run.font.color.rgb = _pptx_rgb("FFFFFF")
                        except Exception:
                            pass
        # 表头底色
        try:
            from pptx.oxml.ns import qn as _q2
            accent = str(th.get("accent", "2B4C7E")).lstrip("#")
            for j in range(ncol):
                c = gt.cell(0, j)
                tcPr = c._tc.get_or_add_tcPr()
                tcPr.set("fill", "1")
                from lxml import etree as _et
                solid = tcPr.find(_q2("a:solidFill"))
                if solid is None:
                    solid = _et.SubElement(tcPr, _q2("a:solidFill"))
                clr = solid.find(_q2("a:srgbClr"))
                if clr is None:
                    clr = _et.SubElement(solid, _q2("a:srgbClr"))
                clr.set("val", accent)
        except Exception:
            pass
        if body_ph is not None:
            try:
                body_ph.text_frame.text = ""
            except Exception:
                pass
    except Exception:
        pass


@tool(
        {
            "type": "function",
            "function": {
                "name": "secret_store",
                "description": "密钥保险箱：DPAPI 加密托管 API key/令牌等敏感值。action=set 保存（value 只写不显示）/ get 按名取用 / delete 删除 / list 仅列出名称",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "description": "set / get / delete / list"},
                        "name": {"type": "string", "description": "密钥名称（如 openai_key）"},
                        "value": {"type": "string", "description": "set 必填：要托管的敏感值"},
                    },
                    "required": ["action"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='加密密钥存储',
    preactivate=(('密钥', 'api key', '令牌', '保险箱', '托管密码'),),
)
def secret_store(action="get", name="", value=""):
    """密钥保险箱：set / get / delete / list。value 只写不显示；list 只返回名称。"""
    act = str(action or "get").strip().lower()
    name = str(name or "").strip()
    data = _load_secrets()
    if act == "set":
        if not name:
            return "错误：name 必填"
        if not str(value or ""):
            return "错误：value 必填"
        data[name] = str(value)
        if not _save_secrets(data):
            return "错误：保存密钥失败"
        permissions.audit("secret_set", name, "值已加密保存", result="ok")
        return f"密钥「{name}」已加密保存（调用 secret_get(name) 取用）"
    if act == "get":
        if not name:
            return "错误：name 必填"
        if name not in data:
            return f"未找到密钥「{name}」"
        return str(data[name])
    if act == "delete":
        if not name:
            return "错误：name 必填"
        if name not in data:
            return f"未找到密钥「{name}」"
        data.pop(name, None)
        _save_secrets(data)
        permissions.audit("secret_delete", name, "删除")
        return f"已删除密钥「{name}」"
    if act == "list":
        return "已保存密钥：" + ("、".join(sorted(data.keys())) if data else "（空）")
    return "错误：action 仅支持 set / get / delete / list"


@tool(
        {
            "type": "function",
            "function": {
                "name": "kv_store",
                "description": "嵌入式键值存储：set 写入（可选 TTL 过期）/ get 读取 / delete 删除 / keys 列出全部 / search 按键或值模糊检索。适合缓存、配置、轻量状态（Redis 的零部署替代）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "description": "set / get / delete / keys / search"},
                        "key": {"type": "string", "description": "set/get/delete 必填：键"},
                        "value": {"type": "string", "description": "set 必填：值（上限可配置 WHALETALK_KV_VALUE_MAX_BYTES，默认 1MB；0=不限）"},
                        "ttl_seconds": {"type": "integer", "description": "可选：set 时有效秒数（0=长期）"},
                        "pattern": {"type": "string", "description": "search 必填：键或值的模糊检索关键词"},
                    },
                    "required": ["action"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='轻量键值存储（缓存/状态）',
    preactivate=(('键值', 'kv存储', '缓存读写', '轻量状态'),),
)
def kv_store(action="get", key="", value="", pattern="", ttl_seconds=0):
    """嵌入式键值存储：set（可选 TTL）/ get / delete / keys / search。"""
    act = str(action or "get").strip().lower()
    if act not in ("set", "get", "delete", "keys", "search"):
        return "错误：action 仅支持 set / get / delete / keys / search"
    try:
        import diskcache
    except ImportError:
        return "未安装 diskcache，请先执行 pip_install diskcache 后重试"
    if not _dc.KV_CACHE_DIR:
        return "错误：KV 存储未初始化"
    try:
        os.makedirs(_dc.KV_CACHE_DIR, exist_ok=True)
    except Exception:
        return "错误：KV 目录创建失败"
    try:
        with diskcache.Cache(_dc.KV_CACHE_DIR) as cache:
            if act == "set":
                k = str(key or "").strip()
                if not k:
                    return "错误：set 需要 key"
                if len(k) > 256:
                    return "错误：key 过长（上限 256 字符）"
                # 区分 None 与 0/False：None 存空串，0/False 保留字面值
                v = str(value if value is not None else "")
                if over_limit(len(v.encode("utf-8", "replace")), KV_VALUE_MAX_BYTES):
                    return f"错误：value 超过 {KV_VALUE_MAX_BYTES // 1024 // 1024}MB 上限"
                try:
                    ttl = max(0, min(365 * 24 * 3600, int(ttl_seconds or 0)))
                except (TypeError, ValueError):
                    ttl = 0
                cache.set(k, v, expire=ttl or None)
                n = len(cache)
                ttl_txt = f"TTL {ttl}s" if ttl else "长期有效"
                return f"已写入 key={k}（{ttl_txt}，当前共 {n} 个键）"
            if act == "get":
                k = str(key or "").strip()
                if not k:
                    return "错误：get 需要 key"
                v = cache.get(k)
                if v is None:
                    return f"key={k} 不存在或已过期"
                return f"key={k}: {v}"
            if act == "delete":
                k = str(key or "").strip()
                if not k:
                    return "错误：delete 需要 key"
                if k in cache:
                    del cache[k]
                    return f"已删除 key={k}"
                return f"key={k} 不存在"
            if act == "keys":
                keys = [k for k in cache.iterkeys() if not k.startswith("_")]
                if not keys:
                    return "KV 存储为空"
                lines = [f"共 {len(keys)} 个键："]
                for i, k in enumerate(sorted(keys), 1):
                    try:
                        v = cache.get(k) or ""
                        lines.append(f"{i}. {k} = {str(v)[:80]}")
                    except Exception:
                        lines.append(f"{i}. {k} = ?")
                return "\n".join(lines)
            # search
            pat = str(pattern or "").strip().lower()
            if not pat:
                return "错误：search 需要 pattern"
            hits = []
            for k in cache.iterkeys():
                if k.startswith("_"):
                    continue
                try:
                    v = str(cache.get(k) or "")
                except Exception:
                    continue
                if pat in k.lower() or pat in v.lower():
                    hits.append(f"{k}: {v[:120]}")
                    if len(hits) >= 50:
                        break
            if not hits:
                return f"未找到包含「{pattern}」的键或值"
            return f"命中 {len(hits)} 项：\n" + "\n".join(hits)
    except Exception as e:
        return f"错误：KV 操作失败: {e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "create_doc",
                "description": "创建文档。.md/.html 原生；.docx 用 python-docx 渲染 Markdown 富文本(标题/加粗/列表/表格/代码，内置 md→docx 导出)，中文字体自动处理，可设 style；支持 source 直接读取 .md 文件转换。不支持 .pptx/.pdf，分别用 pptx_create/pdf_create",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "文档绝对路径"},
                        "content": {"type": "string", "description": "文档内容（Markdown 或 HTML 文本）；与 source 二选一"},
                        "source": {"type": "string", "description": "可选：源文件路径（如 .md）；传入后读取其内容作为 content"},
                        "doc_type": {"type": "string", "description": "md / html / docx，默认按扩展名推断"},
                        "style": {"type": "string", "description": "docx 可选：样式预设 default/formal/blueprint（默认 default）"},
                    },
                    "required": ["path"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='创建文档（md/html/docx）',
    preactivate=(('写', '保存', '创建', '生成'),),
)
def create_doc(path, content="", doc_type="", style="default", source=""):
    """创建文档：.md/.html 原生；.docx 用 markdown→Word 富文本（标题/加粗/列表/表格/代码/图片）。
    source 可直接指向 .md 文件实现 md→docx 导出；style 为 docx 样式预设名（default/formal/blueprint 等，可扩展 assets/templates/docx_styles.json）。"""
    if not str(path or "").strip():
        return "错误：path 必填"
    ok, reason = permissions.check_filesystem(path, write=True)
    if not ok:
        return reason
    p = permissions.resolve(path)
    src_text, serr = _read_doc_source(source)
    if serr:
        return serr
    if src_text is not None:
        content = src_text
    if not str(content or "").strip() and not str(source or "").strip():
        return "错误：需要提供 content（文档内容）或 source（源文件路径）"
    ext = (doc_type or "").lower() or os.path.splitext(p)[1].lstrip(".").lower()
    if ext not in ("md", "html", "htm", "docx"):
        return (
            f"错误：create_doc 不支持 .{ext or '(无扩展名)'} 格式。"
            "支持 md / html / docx。若需生成 .pptx 请用 pptx_create（或 run_python 写 python-pptx 脚本），"
            "若需生成 PDF 请使用 pdf_create 工具。"
        )
    if ext == "htm":
        ext = "html"
    try:
        if ext == "docx":
            created = not os.path.exists(p)
            if not created:
                try:
                    shutil.copy2(p, p + ".bak")
                except Exception:
                    pass
            _build_docx_markdown(p, _sanitize_xml_text(content or ""), style_name=str(style or "default"))
            extra_check = f"\n[docx_check] {_docx_check_summary(p)}"
        else:
            body = content or ""
            if ext == "html" and not body.lstrip().startswith("<"):
                body = (
                    "<!DOCTYPE html><html lang='zh'><head><meta charset='utf-8'>"
                    "<title>鲸语文档</title></head><body><pre>"
                    + body.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                    + "</pre></body></html>"
                )
            created, _ = _atomic_write(p, body)
            extra_check = ""
        permissions.audit("create_doc", p, f"{ext} {len(content or '')} 字符")
        return f"已创建文档 {p}（{'新建' if created else '覆盖并备份 .bak'}，{ext} 格式）" + extra_check
    except Exception as e:
        return f"错误：文档创建失败: {e}"


# ── S7: markdown → docx 富文本渲染辅助 ─────────────────────────────────
_INLINE_RE = re.compile(r"(\*\*[^*]+\*\*|\*[^*\s][^*]*\*|`[^`]+`|\[[^\]\n]+]\([^)\s]+\))")

def _md_inline_to_runs(paragraph, text):
    """把 markdown 行内语法写到 docx paragraph 上：**bold** / *italic* / `code` / [t](url)。"""
    text = _sanitize_xml_text(text)

    def emit(seg, bold=False, italic=False, code=False, url=None):
        seg = _sanitize_xml_text(seg)
        if not seg:
            return
        if url:
            # 真超链接：w:hyperlink 包裹 run（带 r:id 关系）
            _add_docx_hyperlink(paragraph, seg, url, bold=bold, italic=italic)
            return
        run = paragraph.add_run(seg)
        run.bold = bold
        run.italic = italic
        if code:
            run.font.name = "Consolas"
            try:
                rPr = run._element.get_or_add_rPr()
                from docx.oxml.ns import qn
                rFonts = rPr.find(qn("w:rFonts"))
                if rFonts is None:
                    from docx.oxml import OxmlElement
                    rFonts = OxmlElement("w:rFonts")
                    rPr.append(rFonts)
                rFonts.set(qn("w:ascii"), "Consolas")
                rFonts.set(qn("w:hAnsi"), "Consolas")
                rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
            except Exception:
                pass
        _set_run_cjk(run)
    # 分割加粗/斜体/代码/链接
    pos = 0
    for m in _INLINE_RE.finditer(str(text or "")):
        if m.start() > pos:
            emit(text[pos:m.start()])
        tok = m.group(1)
        if tok.startswith("**") and tok.endswith("**") and len(tok) > 4:
            emit(tok[2:-2], bold=True)
        elif tok.startswith("*") and tok.endswith("*") and len(tok) > 2:
            emit(tok[1:-1], italic=True)
        elif tok.startswith("`") and tok.endswith("`"):
            emit(tok[1:-1], code=True)
        elif tok.startswith("[") and "](" in tok:
            seg, _, url = tok[1:].partition("](")
            emit(seg, url=url.rstrip(")"))
        pos = m.end()
    if pos < len(str(text or "")):
        emit(text[pos:])
    return paragraph


def _add_docx_hyperlink(paragraph, text, url, bold=False, italic=False):
    """在 docx paragraph 上追加一个可点击超链接 run。"""
    try:
        from docx.opc.constants import RELATIONSHIP_TYPE
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
        part = paragraph.part
        r_id = part.relate_to(url, RELATIONSHIP_TYPE.HYPERLINK, is_external=True)
        hyperlink = OxmlElement("w:hyperlink")
        hyperlink.set(qn("r:id"), r_id)
        new_run = OxmlElement("w:r")
        rPr = OxmlElement("w:rPr")
        # 样式：蓝色 + 下划线
        c = OxmlElement("w:color")
        c.set(qn("w:val"), "0563C1")
        rPr.append(c)
        u = OxmlElement("w:u")
        u.set(qn("w:val"), "single")
        rPr.append(u)
        if bold:
            b = OxmlElement("w:b")
            rPr.append(b)
        if italic:
            i = OxmlElement("w:i")
            rPr.append(i)
        new_run.append(rPr)
        t = OxmlElement("w:t")
        t.text = text
        new_run.append(t)
        hyperlink.append(new_run)
        paragraph._p.append(hyperlink)
        _set_run_cjk_xml(new_run)
    except Exception:
        # 降级：无关系挂接，仅下划线视觉链接
        run = paragraph.add_run(text)
        run.underline = True
        _set_run_cjk(run)


def _set_run_cjk_xml(run_el):
    """给 w:r XML 元素补 rFonts eastAsia（超链接 run 无法走 python-docx run 对象）。"""
    try:
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
        rPr = run_el.find(qn("w:rPr"))
        if rPr is None:
            rPr = OxmlElement("w:rPr")
            run_el.insert(0, rPr)
        rf = rPr.find(qn("w:rFonts"))
        if rf is None:
            rf = OxmlElement("w:rFonts")
            rPr.insert(0, rf)
        rf.set(qn("w:eastAsia"), "Microsoft YaHei")
    except Exception:
        pass


def _set_run_cjk(run):
    """docx run 设置中日韩字体（eastAsia），否则中文走默认西文字体易变方块。"""
    try:
        from docx.oxml.ns import qn
        rPr = run._element.get_or_add_rPr()
        rFonts = rPr.find(qn("w:rFonts"))
        if rFonts is None:
            from docx.oxml import OxmlElement
            rFonts = OxmlElement("w:rFonts")
            rPr.insert(0, rFonts)
        rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
        if run.font.name is None:
            rFonts.set(qn("w:ascii"), "Calibri")
            rFonts.set(qn("w:hAnsi"), "Calibri")
    except Exception:
        pass


def _load_docx_styles():
    """加载 docx 样式预设（assets/templates/docx_styles.json，可扩展），缺省回退 default。"""
    _fallback = {
        "title_color": "2B4C7E", "body_font": "Microsoft YaHei", "body_size": 11,
        "heading_font": "Microsoft YaHei",
        "heading_color_level": ["17365D", "2B4C7E", "3A6EA5", "5B7B9A"],
    }
    try:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        path = os.path.join(base, "assets", "templates", "docx_styles.json")
        if os.path.isfile(path):
            import json as _json
            with open(path, encoding="utf-8") as f:
                data = _json.load(f)
            return dict(data)
    except Exception:
        pass
    return {"default": _fallback}


def _build_docx_markdown(out_path, content, style_name="default"):
    """把 Markdown 渲染为富 .docx（标题/加粗/列表/表格/代码/引用/图片）。style_name 取自 docx_styles.json。"""
    from docx import Document
    from docx.shared import Pt, RGBColor
    content = _sanitize_xml_text(content)
    try:
        import mdparse
    except Exception:
        mdparse = None
    doc = Document()
    # P1：应用样式预设（正文字体/字号、标题色）
    presets = _load_docx_styles()
    preset = presets.get(str(style_name or "default")) or presets.get("default") or {}
    body_font = str(preset.get("body_font") or "Microsoft YaHei")
    body_size = float(preset.get("body_size") or 11)
    title_color = str(preset.get("title_color") or "2B4C7E")
    heading_font = str(preset.get("heading_font") or body_font)
    hcolors = preset.get("heading_color_level") or []
    try:
        from docx.oxml.ns import qn
        style = doc.styles["Normal"]
        style.font.name = "Calibri"
        style.font.size = Pt(body_size)
        style.element.rPr.rFonts.set(qn("w:eastAsia"), body_font)
    except Exception:
        pass

    def add_para(text="", style=None):
        return doc.add_paragraph(text, style=style)

    blocks = mdparse.parse_blocks(content) if mdparse else _fallback_blocks(content)
    for blk in blocks:
        kind = blk[0]
        body = blk[1]
        try:
            if kind == "code":
                p = doc.add_paragraph()
                p.paragraph_format.left_indent = Pt(18)
                p.paragraph_format.space_after = Pt(6)
                for line in str(body).split("\n"):
                    r = p.add_run(_sanitize_xml_text(line) if not p.runs else "\n" + _sanitize_xml_text(line))
                    r.font.name = "Consolas"
                    r.font.size = Pt(9.5)
                    _set_run_cjk(r)
                # 浅灰底纹（单段浅色）
                try:
                    from docx.oxml import OxmlElement
                    from docx.oxml.ns import qn as _qn
                    shd = OxmlElement("w:shd")
                    shd.set(_qn("w:val"), "clear")
                    shd.set(_qn("w:fill"), "F2F2F2")
                    p._p.get_or_add_pPr().append(shd)
                except Exception:
                    pass
            elif kind == "table":
                rows = _md_table_rows(body)
                if len(rows) >= 1:
                    ncol = max(len(r) for r in rows)
                    t = doc.add_table(rows=len(rows), cols=ncol)
                    t.style = "Light Grid Accent 1"
                    for i, r in enumerate(rows):
                        for j in range(ncol):
                            cell = t.cell(i, j)
                            cell.text = ""
                            para = cell.paragraphs[0]
                            _md_inline_to_runs(para, r[j] if j < len(r) else "")
                            if i == 0:
                                for run in para.runs:
                                    run.bold = True
            elif kind == "list":
                ordered = False
                for ln in str(body).split("\n"):
                    s = ln.strip()
                    if not s:
                        continue
                    if s[:1].isdigit() and s[1:2] in (".", ")"):
                        ordered = True
                for ln in str(body).split("\n"):
                    s = ln.strip()
                    if not s:
                        continue
                    is_ordered = s[:1].isdigit() and s[1:2] in (".", ")")
                    style_name = "List Number" if (ordered or is_ordered) else "List Bullet"
                    if is_ordered:
                        s = s.split(".", 1)[1] if "." in s[:4] else s
                    elif s.startswith("- ") or s.startswith("* "):
                        s = s[2:]
                    p = doc.add_paragraph(style=style_name)
                    _md_inline_to_runs(p, s)
            elif kind.startswith("h"):
                try:
                    level = min(int(kind[1]), 4)
                except ValueError:
                    level = 1
                htext = str(body).strip()
                p = doc.add_heading("", level=level)
                _md_inline_to_runs(p, htext)
                # P1：标题配色（取自样式预设 heading_color_level / title_color）
                try:
                    hc = None
                    if hcolors and level <= len(hcolors):
                        hc = str(hcolors[level - 1])
                    if not hc:
                        hc = title_color
                    hc = hc.lstrip("#")
                    for run in p.runs:
                        run.font.color.rgb = RGBColor.from_string(hc)
                        run.font.name = heading_font
                        _set_run_cjk(run)
                except Exception:
                    pass
            elif kind == "quote":
                for ln in str(body).split("\n"):
                    p = doc.add_paragraph()
                    p.paragraph_format.left_indent = Pt(18)
                    _md_inline_to_runs(p, ln)
                    for run in p.runs:
                        run.italic = True
            elif kind == "hr":
                p = doc.add_paragraph()
                p.add_run("――――――――――――")
            else:  # plain
                for para_txt in str(body).split("\n"):
                    if not para_txt.strip():
                        continue
                    img_path = _docx_image_path_from_line(para_txt)
                    if img_path is not None:
                        _docx_add_picture(doc, img_path)
                        continue
                    p = doc.add_paragraph()
                    _md_inline_to_runs(p, para_txt)
        except Exception:
            # 单块失败不中断整文档（降级为纯文本行）
            try:
                doc.add_paragraph(_sanitize_xml_text(str(body)))
            # silent-except: 单块降级写入失败不影响其它块，最终 doc.save 会暴露硬错误
            except Exception:
                pass
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    doc.save(out_path)


def _docx_image_path_from_line(line):
    """从 markdown 图片行 `![alt](path)` 提取本地图片路径；非图片行返回 None。"""
    s = str(line or "").strip()
    if not (s.startswith("![") and "](" in s):
        return None
    alt_end = s.find("](")
    rest = s[alt_end + 2:]
    url = rest.split(")")[0].strip()
    if not url:
        return None
    url = url.split(" ")[0]
    if url.startswith(("http://", "https://", "data:")):
        return None  # 远程/内联不支持，跳过（docx 需本地文件）
    return url


def _docx_add_picture(doc, path):
    """把本地图片插入 docx 末尾；失败静默（路径无效/格式不支持时降级为占位文本）。"""
    try:
        p = permissions.resolve(path)
        if p and os.path.isfile(p):
            from docx.shared import Inches
            doc.add_picture(p, width=Inches(5.5))
            return
        doc.add_paragraph(f"[图片未能插入: {path}]")
    except Exception:
        try:
            doc.add_paragraph(f"[图片未能插入: {path}]")
        except Exception:
            pass


def _fallback_blocks(content):
    """mdparse 不可用时：纯文本退化为逐行 plain 块，保底可生成。"""
    return [("plain", ln) for ln in str(content or "").splitlines() if ln.strip()]


# ── HTML/CSS 设计 → 高清 PNG 渲染（AI 以 HTML 排版出图）────────────────
# AI 反馈"专业排版是短板、想用 HTML/CSS 渲染路线"：让 AI 用擅长的 HTML/CSS 设计整页，
# 经无头浏览器(优先系统 Edge，回退 playwright chromium)渲染成指定视口高清 PNG。
# 产物 PNG 可直接用于演示、或后续由工具把多张 PNG 拼成 PPT 页。
_HTML_RENDER_LOCK = None  # 惰性 threading.Lock（playwright 非线程安全，串行化）


def _html_render_lock():
    global _HTML_RENDER_LOCK
    if _HTML_RENDER_LOCK is None:
        import threading
        _HTML_RENDER_LOCK = threading.Lock()
    return _HTML_RENDER_LOCK


# ── 可复用渲染通道：常驻浏览器 + 专属线程（渲染提速关键）────────────────────
# 为什么用专属线程：Playwright 同步 API **线程亲和**（跨线程用同一 Playwright 对象
# 会报错），而工具在可变线程池里执行。把浏览器固定在一个自有线程、用队列串行处理
# 渲染请求：既复用了浏览器（省去每次 ~0.5-1s 启动），又天然线程安全。
# GPU：默认让 Chromium 走 D3D11/ANGLE 用独显（headless 默认常退化为 SwiftShader 纯
# CPU），WHALETALK_HTML_GPU=0 可关闭。
class _RenderChannel:
    _instance = None
    _instance_lock = threading.Lock()

    def __init__(self):
        self._q = queue.Queue()
        self._thread = None
        self._ready = threading.Event()
        self._start_lock = threading.Lock()
        self._ok = False
        self._launch_error = None

    @classmethod
    def instance(cls):
        with cls._instance_lock:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance

    @staticmethod
    def _launch_args():
        if str(os.environ.get("WHALETALK_HTML_GPU", "1")).strip().lower() in ("0", "false", "no", "off"):
            return ["--no-sandbox", "--disable-gpu"]
        return ["--no-sandbox", "--enable-gpu", "--ignore-gpu-blocklist",
                "--use-angle=d3d11", "--enable-unsafe-swiftshader"]

    def _worker(self):
        pw = browser = None
        try:
            from playwright.sync_api import sync_playwright
            pw = sync_playwright().start()
            args = self._launch_args()
            last_exc = None
            for kw in ({"channel": "msedge", "args": args}, {"args": args}):
                try:
                    browser = pw.chromium.launch(**kw)
                    break
                except Exception as e:  # noqa: BLE001
                    last_exc = e
                    browser = None
            if browser is None and last_exc is not None:
                self._launch_error = str(last_exc)
        except Exception as e:  # noqa: BLE001
            self._launch_error = str(e)
            browser = None
        if browser is None:
            self._ok = False
            self._ready.set()
            while True:  # 排空队列，避免调用方永久等待
                job = self._q.get()
                if job is None:
                    break
                _fn, box = job
                box["error"] = RuntimeError("无法启动浏览器（Playwright / 系统 Edge 缺失？）")
                box["done"].set()
            return
        self._ok = True
        self._ready.set()
        while True:
            job = self._q.get()
            if job is None:
                break
            fn, box = job
            try:
                box["result"] = fn(browser)
            except Exception as e:
                box["error"] = e
            finally:
                box["done"].set()
        for obj, meth in ((browser, "close"), (pw, "stop")):
            try:
                if obj is not None:
                    getattr(obj, meth)()
            except Exception:
                pass

    def _ensure(self):
        with self._start_lock:
            if self._thread is None or not self._thread.is_alive():
                self._ready.clear()
                self._thread = threading.Thread(target=self._worker, name="wt-render", daemon=True)
                self._thread.start()
            self._ready.wait(30)

    def run(self, fn, timeout=300):
        """在渲染线程里执行 fn(browser)；浏览器不可用时返回 None。"""
        self._ensure()
        if not self._ok:
            return None
        box = {"done": threading.Event(), "result": None, "error": None}
        self._q.put((fn, box))
        if not box["done"].wait(timeout):
            raise TimeoutError("渲染通道超时")
        if box["error"] is not None:
            raise box["error"]
        return box["result"]

    def error_hint(self):
        """浏览器不可用时的可执行提示（含底层启动错误，区分包缺失/内核缺失）。"""
        msg = str(self._launch_error or "")
        if "Executable doesn't exist" in msg or "playwright install" in msg:
            return ("浏览器内核缺失或与 Playwright 版本不匹配，请运行 "
                    "`playwright install chromium` 安装内核（或安装系统 Microsoft Edge）")
        return "需已装 playwright，系统有 Edge 最佳"

    def close(self):
        try:
            self._q.put(None)
        except Exception:
            pass


_RENDER_CHANNEL = None


def _render_channel():
    global _RENDER_CHANNEL
    if _RENDER_CHANNEL is None:
        _RENDER_CHANNEL = _RenderChannel.instance()
        try:
            atexit.register(_RENDER_CHANNEL.close)
        except Exception:
            pass
    return _RENDER_CHANNEL


# 本地图片内联 + 临时文件渲染：修复「data: URI 无 base URL → 本地相对图片加载失败」与
# 「大内容 data: URI 触发 ERR_ABORTED」两类问题（此前 html_render/html_to_pdf/html_to_ppt 共用该缺陷）。
_INLINE_IMG_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".ico"}
_INLINE_IMG_MIME = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".gif": "image/gif", ".webp": "image/webp", ".svg": "image/svg+xml",
    ".bmp": "image/bmp", ".ico": "image/x-icon",
}
_HTML_SRC_RE = re.compile(r'''(?P<pre>\bsrc\s*=\s*)(?P<q>["'])(?P<url>[^"']+)(?P=q)''', re.I)
_HTML_CSSURL_RE = re.compile(r'''url\(\s*(?P<q>["']?)(?P<url>[^"')]+)(?P=q)\s*\)''', re.I)
_RENDER_TMP_NAME = ".render_tmp"


def _local_image_data_uri(url, base_dir, cache):
    """本地图片路径 → data URI；非本地/非图片/不存在 → None。"""
    if not url:
        return None
    from urllib.parse import unquote
    u = unquote(str(url).strip())
    if u.lower().startswith(("data:", "http://", "https://", "//", "#", "mailto:", "blob:")):
        return None
    ext = os.path.splitext(u.split("?", 1)[0])[1].lower()
    if ext not in _INLINE_IMG_EXT:
        return None
    path = u.replace("/", os.sep).replace("\\", os.sep)
    if not os.path.isabs(path):
        path = os.path.join(base_dir or ".", path)
    path = os.path.abspath(path)
    if path in cache:
        return cache[path]
    cache[path] = None  # 先占位：失败不重复读盘
    try:
        if os.path.isfile(path) and os.path.getsize(path) <= 30 * 1024 * 1024:
            import base64
            with open(path, "rb") as f:
                b64 = base64.b64encode(f.read()).decode("ascii")
            uri = f"data:{_INLINE_IMG_MIME.get(ext, 'application/octet-stream')};base64,{b64}"
            cache[path] = uri
            return uri
    except Exception:
        pass
    return None


def _inline_local_images(html_doc, base_dir=None):
    """把 HTML 内引用的本地图片（相对/绝对路径）内联为 data URI。
    图片以 data URI 进 DOM 后不再依赖 base URL / file:// 子资源策略，稳定可渲染。"""
    if not html_doc:
        return html_doc
    cache = {}

    def _sub_src(m):
        uri = _local_image_data_uri(m.group("url"), base_dir, cache)
        return f'{m.group("pre")}{m.group("q")}{uri}{m.group("q")}' if uri else m.group(0)

    def _sub_css(m):
        uri = _local_image_data_uri(m.group("url"), base_dir, cache)
        return f'url("{uri}")' if uri else m.group(0)

    out = _HTML_SRC_RE.sub(_sub_src, html_doc)
    out = _HTML_CSSURL_RE.sub(_sub_css, out)
    return out


def _prep_html_doc(content, base_dir=None):
    """HTML 片段/整页 → 补全成可渲染文档，并内联本地图片。返回 html_doc。"""
    html_doc = str(content or "")
    if not html_doc.strip():
        return ""
    if not html_doc.lstrip().lower().startswith("<!doctype") and not html_doc.lstrip().lower().startswith("<html"):
        html_doc = ("<!DOCTYPE html><html lang='zh'><head><meta charset='utf-8'>"
                    "<style>html,body{margin:0;padding:0}*{box-sizing:border-box}</style></head>"
                    f"<body>{html_doc}</body></html>")
    return _inline_local_images(html_doc, base_dir)


def _render_base_dir(base_dir=None):
    return base_dir or _dc.WORKING_DIR or permissions.WORKSPACE_DIR or tempfile.gettempdir()


def _safe_rm_temp(path):
    """删除渲染临时文件；若临时目录已空顺带删掉（失败静默）。"""
    if not path:
        return
    try:
        os.remove(path)
    except Exception:
        pass
    try:
        os.rmdir(os.path.dirname(path))
    except Exception:
        pass


# 打印基线：Chromium 打印时保证「标题不落单、图表/代码/表格行不跨页撕裂、表头跨页重复」。
# 仅注入到 HTML→PDF（以及显式 print 预览），不影响屏幕渲染。
_PRINT_BASELINE = (
    "<style data-wt='print-baseline'>"
    "@media print{"
    "h1,h2,h3,h4,h5{break-after:avoid-page;page-break-after:avoid}"
    "h1,h2,h3{break-inside:avoid}"
    "img,figure,pre,blockquote,table{break-inside:avoid}"
    "tr,li{break-inside:avoid}"
    "thead{display:table-header-group}"
    "tfoot{display:table-footer-group}"
    "img{max-width:100%}"
    "a{color:inherit;text-decoration:none}"
    "}"
    "</style>"
)


def _inject_head(html_doc, head_html):
    """把 head_html 注入 HTML 的 <head>（无 head 时按位置兜底插入）。"""
    if not html_doc or not head_html:
        return html_doc
    if re.search(r"(?i)</head\s*>", html_doc):
        return re.sub(r"(?i)</head\s*>", head_html + "</head>", html_doc, count=1)
    if re.search(r"(?i)<head[^>]*>", html_doc):
        return re.sub(r"(?i)(<head[^>]*>)", r"\1" + head_html, html_doc, count=1)
    if re.search(r"(?i)<html[^>]*>", html_doc):
        return re.sub(r"(?i)(<html[^>]*>)", r"\1<head><meta charset='utf-8'>" + head_html + "</head>", html_doc, count=1)
    return html_doc + head_html


def _set_title(html_doc, title):
    """设置/替换 <title>（Chromium 会把它写成 PDF 标题元数据）。"""
    t = str(title or "").strip()
    if not t:
        return html_doc
    t = t.replace("<", "&lt;").replace(">", "&gt;")
    tag = f"<title>{t}</title>"
    if re.search(r"(?i)<title[^>]*>.*?</title>", html_doc, re.S):
        return re.sub(r"(?i)<title[^>]*>.*?</title>", tag, html_doc, count=1, flags=re.S)
    return _inject_head(html_doc, tag)


# ── 离线渲染资源（assets/render/）：设计系统 CSS + Mermaid/KaTeX/ECharts + 引导脚本 ──
_RENDER_ASSETS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "render")


def _file_url(path):
    try:
        import pathlib
        return pathlib.Path(path).as_uri()
    except Exception:
        return "file:///" + os.path.abspath(path).replace("\\", "/")


def _inject_render_assets(html_doc, design=True):
    """按文档内容按需注入本地离线资源（设计系统 CSS / 按需 Mermaid·KaTeX·ECharts + 引导脚本）。
    返回 (html_doc, needs_ready)：needs_ready=True 表示注入了需执行 JS 的库，渲染前应等就绪标志。"""
    if not html_doc:
        return html_doc, False
    adir = _RENDER_ASSETS_DIR

    def _asset(name):
        p = os.path.join(adir, name)
        return _file_url(p) if os.path.isfile(p) else ""

    head = []
    if design and _asset("wt-design.css") and "wt-design.css" not in html_doc:
        head.append(f'<link rel="stylesheet" href="{_asset("wt-design.css")}">')
    low = html_doc
    needs_ready = False
    has_katex = re.search(r'class\s*=\s*["\'][^"\']*\btex(-block)?\b', low, re.I)
    has_chart = re.search(r'class\s*=\s*["\'][^"\']*\bwt-chart\b', low, re.I)
    has_mermaid = re.search(r'class\s*=\s*["\'][^"\']*\bmermaid\b', low, re.I)
    if has_katex and _asset("katex.min.js"):
        if "katex.min.css" not in html_doc:
            head.append(f'<link rel="stylesheet" href="{_asset("katex.min.css")}">')
        head.append(f'<script src="{_asset("katex.min.js")}"></script>')
        needs_ready = True
    if has_chart and _asset("echarts.min.js"):
        head.append(f'<script src="{_asset("echarts.min.js")}"></script>')
        needs_ready = True
    if has_mermaid and _asset("mermaid.min.js"):
        head.append(f'<script src="{_asset("mermaid.min.js")}"></script>')
        needs_ready = True
    if needs_ready and _asset("wt-render.js"):
        head.append(f'<script src="{_asset("wt-render.js")}"></script>')
    if not head:
        return html_doc, False
    return _inject_head(html_doc, "".join(head)), needs_ready


def _prepare_render_doc(content, base_dir=None, design=True):
    """渲染文档准备：片段补全 + 本地图片内联 + 按需注入离线资源。返回 (html_doc, needs_ready)。"""
    html_doc = _prep_html_doc(content, base_dir)
    if not html_doc:
        return "", False
    return _inject_render_assets(html_doc, design=design)


def _wait_render_ready(pg, wait_selector=None, extra_wait=300, expect_ready=False):
    """渲染就绪等待：字体加载完成（+ 可选 JS 库就绪标志 + 可选选择器 + 兜底延时）。"""
    try:
        pg.wait_for_function(
            "() => document.fonts ? document.fonts.status === 'loaded' : true", timeout=3000
        )
    except Exception:
        pass
    if expect_ready:
        try:
            pg.wait_for_function(
                "() => document.documentElement.getAttribute('data-wt-ready') === '1'", timeout=6000
            )
        except Exception:
            pass
    sel = str(wait_selector or "").strip()
    if sel:
        try:
            pg.wait_for_selector(sel, timeout=8000)
        except Exception:
            pass
    try:
        pg.wait_for_timeout(max(0, int(extra_wait)))
    except Exception:
        pass


def _goto_html_doc(pg, html_doc, base_dir=None, media=None, wait_selector=None,
                   extra_wait=300, expect_ready=False):
    """把 HTML 写入本地临时文件并以 file:// 打开（大内容不受 data: URL 导航上限限制）。
    media='print' 模拟打印媒体；expect_ready=True 等 JS 图表/公式渲染完成。返回临时文件路径。"""
    import pathlib
    d = os.path.join(_render_base_dir(base_dir), _RENDER_TMP_NAME)
    os.makedirs(d, exist_ok=True)
    fd, path = tempfile.mkstemp(suffix=".html", dir=d)
    os.close(fd)
    with open(path, "w", encoding="utf-8") as f:
        f.write(html_doc)
    pg.goto(pathlib.Path(path).as_uri(), wait_until="load")
    if media in ("print", "screen"):
        try:
            pg.emulate_media(media=media)
        except Exception:
            pass
    _wait_render_ready(pg, wait_selector=wait_selector, extra_wait=extra_wait, expect_ready=expect_ready)
    return path




def _html_to_pngs(items, w, h, sc, full_page, base_dir=None):
    """批量渲染 HTML→PNG（复用常驻浏览器通道，避免每页起停浏览器）。"""
    try:
        todo = []
        for html_s, out_path in items:
            hdoc, needs_ready = _prepare_render_doc(html_s, base_dir)
            if not hdoc:
                continue
            todo.append((hdoc, out_path, needs_ready))
        if not todo:
            return "无有效 HTML 内容"
        w, h, sc = int(w), int(h), clamp_int(sc or 1, 1, lo=1, hi=3)

        def _do(browser):
            for hdoc, out_path, needs_ready in todo:
                # 视口用 CSS 尺寸 w/h，仅靠 device_scale_factor 超采样。
                pg = browser.new_page(viewport={"width": w, "height": h},
                                      device_scale_factor=sc)
                tmp = None
                try:
                    tmp = _goto_html_doc(pg, hdoc, base_dir, expect_ready=needs_ready)
                    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
                    pg.screenshot(path=out_path, full_page=bool(full_page))
                finally:
                    try:
                        pg.close()
                    except Exception:
                        pass
                    if tmp:
                        _safe_rm_temp(tmp)
            return True

        if _render_channel().run(_do, timeout=300) is not True:
            return f"批量 HTML 渲染失败：浏览器通道不可用（{_render_channel().error_hint()}）"
        return None
    except Exception as e:
        return f"批量 HTML 渲染失败: {e}（需已装 playwright，系统有 Edge 最佳）"


def _html_to_png(content, out_path, w, h, sc, full_page, base_dir=None, media=None, wait_selector=None):
    """渲染 HTML 字符串到 PNG（共用常驻浏览器通道）。
    自动补全 HTML、内联本地图片、写临时文件以 file:// 打开、等字体就绪、优先系统 Edge。
    成功返回 None，失败返回错误串。"""
    try:
        html_doc, needs_ready = _prepare_render_doc(content, base_dir)
        if not html_doc:
            return "HTML 内容为空"

        def _do(browser):
            pg = browser.new_page(viewport={"width": int(w), "height": int(h)},
                                  device_scale_factor=int(sc))
            tmp = None
            try:
                tmp = _goto_html_doc(pg, html_doc, base_dir, media=media,
                                     wait_selector=wait_selector, expect_ready=needs_ready)
                os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
                pg.screenshot(path=out_path, full_page=bool(full_page))
            finally:
                try:
                    pg.close()
                except Exception:
                    pass
                if tmp:
                    _safe_rm_temp(tmp)
            return True

        if _render_channel().run(_do, timeout=300) is not True:
            return f"HTML 渲染失败：浏览器通道不可用（{_render_channel().error_hint()}）"
        return None
    except Exception as e:
        return f"HTML 渲染失败: {e}（需已装 playwright，可用 pip_install playwright；系统有 Edge 最佳）"


@tool(
        {
            "type": "function",
            "function": {
                "name": "html_render",
                "description": "HTML/CSS 渲染成 PNG（本地 Edge，免 chromium）：设 width/height 出该尺寸整页图，可作 PPT 页素材/演示图，支持 flex/grid/渐变/中文",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "html": {"type": "string", "description": "HTML/CSS 内容（完整 <html> 或用 body 片段，自动补全），与 source_path 二选一"},
                        "source_path": {"type": "string", "description": "可选：从本地 .html 文件读取（与 html 二选一）"},
                        "output": {"type": "string", "description": "输出 PNG 绝对路径（须在允许目录内；扩展名 .png/.jpg）"},
                        "width": {"type": "integer", "description": "可选：视口宽 px（默认 1280）"},
                        "height": {"type": "integer", "description": "可选：视口高 px（默认 720，16:9）"},
                        "scale": {"type": "integer", "description": "可选：超采样倍数 1-3（默认 1；2~3 更清晰但文件更大）"},
                        "full_page": {"type": "boolean", "description": "可选：true=整页截图(不限高)；false=仅视口高（默认 false）"},
                        "media": {"type": "string", "description": "可选：screen（默认）或 print——print 模拟打印媒体，用于「所见即 PDF」预览"},
                        "wait_selector": {"type": "string", "description": "可选：等待该 CSS 选择器出现后再截图（JS 图表/字体就绪）"},
                    },
                    "required": ["output"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='HTML 渲染成图',
    preactivate=(('写', '保存', '创建', '生成'),),
)
def html_render(html="", source_path="", output="", width=1280, height=720,
                scale=1, full_page=False, media="screen", wait_selector=""):
    """把 HTML/CSS 渲染成 PNG（无头浏览器，优先系统 Edge）。返回产物路径/错误。"""
    if not str(output or "").strip():
        return "错误：output 必填"
    if str(html or "").strip() and str(source_path or "").strip():
        return "错误：html 与 source_path 只能二选一"
    content = str(html or "")
    if not content.strip():
        if not str(source_path or "").strip():
            return "错误：html 或 source_path 必填"
        sp = permissions.resolve(source_path)
        if not sp or not os.path.isfile(sp):
            return f"错误：源文件不存在：{source_path}"
        ok, reason = permissions.check_filesystem(sp, write=False)
        if not ok:
            return reason
        try:
            with open(sp, encoding="utf-8", errors="replace") as f:
                content = f.read(2_000_000)
        except Exception as e:
            return f"错误：读取源文件失败: {e}"
    if not content.strip():
        return "错误：HTML 内容为空"
    out = permissions.resolve(output)
    if not out:
        return "错误：输出路径无效"
    ext = os.path.splitext(out)[1].lower()
    if ext not in (".png", ".jpg", ".jpeg"):
        out += ".png"
    ok, reason = permissions.check_filesystem(out, write=True)
    if not ok:
        return reason
    try:
        w = int(width) or 1280
        h = int(height) or 720
        sc = clamp_int(scale or 1, 1, lo=1, hi=3)
        base_dir = None
        if str(source_path or "").strip():
            _sp = permissions.resolve(source_path)
            base_dir = os.path.dirname(_sp) if _sp else None
        _media = "print" if str(media or "").strip().lower() == "print" else "screen"
        err = _html_to_png(content, out, w, h, sc, bool(full_page), base_dir,
                           media=_media, wait_selector=str(wait_selector or "").strip())
        if err:
            return "错误：" + err
        size = os.path.getsize(out)
        permissions.audit("html_render", out, f"{size} 字节")
        return f"已渲染 HTML 为 {out}（{w}x{h}{'×'+str(sc) if sc>1 else ''}，{size/1024:.0f} KB）"
    except Exception as e:
        return f"错误：HTML 渲染失败: {e}（需已安装 playwright，可用 pip_install playwright；或系统装有 Edge）"


@tool(
        {
            "type": "function",
            "function": {
                "name": "html_to_ppt",
                "description": "把多段 HTML 渲染成整页 PPT：每段 16:9 高清 PNG 各占一页（无模板感），用 HTML/CSS 设计整套演示页再转 PPT，支持 flex/grid/渐变/中文",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "输出 .pptx 绝对路径（须在允许目录内）"},
                        "pages": {"type": "array", "items": {"type": "string"}, "description": "每段为一页的 HTML/CSS（body 片段或完整 <html>）。顺序=页序"},
                        "width": {"type": "integer", "description": "可选：渲染视口宽 px（默认 1280）"},
                        "height": {"type": "integer", "description": "可选：渲染视口高 px（默认 720，16:9）"},
                        "scale": {"type": "integer", "description": "可选：超采样 1-3（默认 2，更清晰）"},
                    },
                    "required": ["path", "pages"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='HTML 生成 PPT',
    preactivate=(('写', '保存', '创建', '生成'),),
)
def html_to_ppt(path, pages, width=1280, height=720, scale=2):
    """把多段 HTML 渲染成整页 PPT（每段一页全幅，无默认模板感，AI 用 HTML 设计专业版式）。"""
    if not str(path or "").strip():
        return "错误：path 必填"
    if not isinstance(pages, list) or not pages or not any(str(p).strip() for p in pages):
        return "错误：pages 必须是 HTML 字符串的非空数组（每项一页）"
    p = permissions.resolve(path)
    if not p:
        return "错误：输出路径无效"
    if not p.lower().endswith(".pptx"):
        p += ".pptx"
    ok, reason = permissions.check_filesystem(p, write=True)
    if not ok:
        return reason
    try:
        from pptx import Presentation
        from pptx.util import Inches as _In
        w = int(width) or 1280
        h = int(height) or 720
        sc = clamp_int(scale or 1, 1, lo=1, hi=3)
        cache_dir = os.path.join(os.path.dirname(p) or ".", ".wt_htmlppt")
        os.makedirs(cache_dir, exist_ok=True)
        base_dir = os.path.dirname(p) or None  # 页面内相对图片以此目录为基准解析
        prs = Presentation()
        prs.slide_width = _In(13.333)
        prs.slide_height = _In(7.5)
        added = 0
        jobs = []  # (html, png_path) 批量渲染用同一浏览器上下文
        png_paths = {}
        for idx, page_html in enumerate(pages, 1):
            html_s = str(page_html or "").strip()
            if not html_s:
                continue
            png_path = os.path.join(cache_dir, f"slide_{idx:02d}.png")
            jobs.append((html_s, png_path))
            png_paths[idx] = png_path
        if jobs:
            berr = _html_to_pngs(jobs, w, h, sc, False, base_dir)
            if berr:
                return f"错误：HTML 渲染失败: {berr}"
        # 已渲染到缓存，逐页插入（失败则逐页回退单页渲染兜底）
        for idx, page_html in enumerate(pages, 1):
            html_s = str(page_html or "").strip()
            if not html_s:
                continue
            png_path = png_paths.get(idx)
            if png_path and not os.path.isfile(png_path):
                err = _html_to_png(html_s, png_path, w, h, sc, False, base_dir)
                if err:
                    return f"错误：第{idx}页 HTML 渲染失败: {err}"
            if not os.path.isfile(png_path):
                return f"错误：第{idx}页未生成图片"
            slide = prs.slides.add_slide(prs.slide_layouts[6])  # 空白版式
            slide.shapes.add_picture(png_path, _In(0), _In(0), width=_In(13.333), height=_In(7.5))
            added += 1
        if added == 0:
            return "错误：无有效页面"
        prs.save(p)
        size = os.path.getsize(p)
        permissions.audit("html_to_ppt", p, f"{added} 页 {size} 字节")
        import shutil
        try:
            shutil.rmtree(cache_dir, ignore_errors=True)
        except Exception:
            pass
        return f"已生成 PPT: {p}（{added} 页全幅 HTML 渲染，{size/1024:.1f} KB）"
    except Exception as e:
        return f"错误：PPT 生成失败: {e}"


@tool(
        {
            "type": "function",
            "function": {
                "name": "html_to_pdf",
                "description": "HTML/CSS 渲染成印刷级 PDF（@page 分页/页边距/横向；可选页眉页脚/页码/标题元数据；自动注入打印分页基线），用 CSS 排版比代码排印美观；走系统 Edge 免 chromium",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "html": {"type": "string", "description": "HTML/CSS 内容（body 片段或完整 <html>，含 <style>），与 source_path 二选一"},
                        "source_path": {"type": "string", "description": "可选：从本地 .html 读取（与 html 二选一）"},
                        "output": {"type": "string", "description": "输出 .pdf 绝对路径（须在允许目录内）"},
                        "size": {"type": "string", "description": "可选：A4/A3/Letter/Legal（默认 A4）"},
                        "margin": {"type": "string", "description": "可选：页边距 CSS 值如 '1cm' 或 '0.5in'（默认 1cm；设 0 则无，适合全幅设计稿转 PDF）"},
                        "landscape": {"type": "boolean", "description": "可选：横向（默认 false）"},
                        "header": {"type": "string", "description": "可选：页眉文字（如文档名/章节）"},
                        "footer": {"type": "string", "description": "可选：页脚文字"},
                        "page_numbers": {"type": "boolean", "description": "可选：页脚显示「当前页 / 总页数」（默认 false）"},
                        "title": {"type": "string", "description": "可选：PDF 标题元数据（写入 <title>，阅读器书签/标题栏可见）"},
                        "css_page_size": {"type": "boolean", "description": "可选：true=以文档内 @page size 决定页面尺寸（图表/单页设计稿用），忽略 size 参数"},
                    },
                    "required": ["output"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='HTML 转 PDF',
    preactivate=(('写', '保存', '创建', '生成'),),
)
def html_to_pdf(html="", source_path="", output="", size="A4", margin="1cm", landscape=False,
                header="", footer="", page_numbers=False, title="", css_page_size=False):
    """HTML/CSS → PDF（无头浏览器 print 渲染，优先系统 Edge）。返回路径/错误。"""
    if not str(output or "").strip():
        return "错误：output 必填"
    if str(html or "").strip() and str(source_path or "").strip():
        return "错误：html 与 source_path 只能二选一"
    content = str(html or "")
    if not content.strip():
        if not str(source_path or "").strip():
            return "错误：html 或 source_path 必填"
        sp = permissions.resolve(source_path)
        if not sp or not os.path.isfile(sp):
            return f"错误：源文件不存在：{source_path}"
        okr, reasonr = permissions.check_filesystem(sp, write=False)
        if not okr:
            return reasonr
        try:
            with open(sp, encoding="utf-8", errors="replace") as f:
                content = f.read(2_000_000)
        except Exception as e:
            return f"错误：读取源文件失败: {e}"
    if not content.strip():
        return "错误：HTML 内容为空"
    out = permissions.resolve(output)
    if not out:
        return "错误：输出路径无效"
    if not out.lower().endswith(".pdf"):
        out += ".pdf"
    ok, reason = permissions.check_filesystem(out, write=True)
    if not ok:
        return reason
    try:
        base_dir = None
        if str(source_path or "").strip():
            _sp = permissions.resolve(source_path)
            base_dir = os.path.dirname(_sp) if _sp else None
        html_doc, needs_ready = _prepare_render_doc(content, base_dir)
        if not html_doc:
            return "错误：HTML 内容为空"
        html_doc = _inject_head(html_doc, _PRINT_BASELINE)   # 打印分页基线（防标题落单/图表撕裂）
        html_doc = _set_title(html_doc, title)               # PDF 标题元数据

        def _esc(s):
            return str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

        header_txt = str(header or "").strip()
        footer_txt = str(footer or "").strip()
        want_hf = bool(header_txt or footer_txt or page_numbers)
        mnum = re.match(r"\s*([0-9.]+)", str(margin or "1cm"))
        margin_val = float(mnum.group(1)) if mnum else 1.0
        top_m = bottom_m = str(margin)
        if want_hf and margin_val < 1.2:
            top_m = bottom_m = "1.2cm"  # 页眉页脚绘制在页边距区，需留出空间
        hf_style = ("font-size:8px;color:#8a97a8;width:100%;padding:0 12mm;"
                    "font-family:'Microsoft YaHei','PingFang SC',sans-serif;")
        header_tpl = f"<div style='{hf_style}'>{_esc(header_txt)}</div>" if header_txt else "<div></div>"
        foot_parts = []
        if footer_txt:
            _ft = (_esc(footer_txt)
                   .replace("{n}", "<span class='pageNumber'></span>")
                   .replace("{total}", "<span class='totalPages'></span>"))
            foot_parts.append(f"<span>{_ft}</span>")
        if page_numbers and "{n}" not in footer_txt and "{total}" not in footer_txt:
            foot_parts.append("<span><span class='pageNumber'></span> / <span class='totalPages'></span></span>")
        footer_tpl = (f"<div style='{hf_style}text-align:center'>{' · '.join(foot_parts)}</div>"
                      if foot_parts else "<div></div>")

        from playwright.sync_api import sync_playwright
        with _html_render_lock(), sync_playwright() as p:
            browser = None
            tmp = None
            try:
                try:
                    browser = p.chromium.launch(channel="msedge", args=["--no-sandbox"])
                except Exception:
                    browser = p.chromium.launch(args=["--no-sandbox"])
                pg = browser.new_page()
                tmp = _goto_html_doc(pg, html_doc, base_dir, extra_wait=400, expect_ready=needs_ready)
                os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
                pdf_kwargs = dict(
                    path=out,
                    margin={"top": top_m, "bottom": bottom_m,
                            "left": str(margin), "right": str(margin)},
                    print_background=True, landscape=bool(landscape),
                    display_header_footer=want_hf,
                    header_template=header_tpl, footer_template=footer_tpl,
                )
                if css_page_size:
                    pdf_kwargs["prefer_css_page_size"] = True
                else:
                    pdf_kwargs["format"] = str(size or "A4").upper()
                pg.pdf(**pdf_kwargs)
            finally:
                if browser is not None:
                    try:
                        browser.close()
                    except Exception:
                        pass
                _safe_rm_temp(tmp)
        sz = os.path.getsize(out)
        permissions.audit("html_to_pdf", out, f"{sz} 字节")
        extra = "，含页眉页脚" if want_hf else ""
        return f"已生成 PDF: {out}（{size} {('横向' if landscape else '纵向')}，{sz/1024:.1f} KB{extra}）"
    except Exception as e:
        return f"错误：PDF 生成失败: {e}（需已装 playwright，系统有 Edge 最佳）"


@tool(
        {
            "type": "function",
            "function": {
                "name": "ppt_layout_check",
                "description": "PPT 版面几何自检：逐页报越界/元素重叠并给坐标。客观问题改一次即可；视觉观感属主观，不必每题都渲染比对",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": ".pptx 文件绝对路径"},
                        "margin": {"type": "number", "description": "可选：距画布边缘的安全边距(英寸，默认 0.05)，元素进入该范围视为贴边"},
                    },
                    "required": ["path"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='PPT 排版自检',
    preactivate=(('ppt', 'pptx', '演示文稿', '读ppt'),),
)
def ppt_layout_check(path, margin=0.05):
    """版面几何自检：越界/重叠/贴边。返回逐页诊断，供 AI 迭代排版。"""
    try:
        from pptx import Presentation
    except ImportError:
        return "错误：需要 python-pptx"
    if not str(path or "").strip():
        return "错误：path 必填"
    p = permissions.resolve(path)
    if not p or not os.path.isfile(p):
        return f"错误：文件不存在：{path}"
    ok, reason = permissions.check_filesystem(p, write=False)
    if not ok:
        return reason
    try:
        m = float(margin or 0.05)
        prs = Presentation(p)
        SW = prs.slide_width.inches
        SH = prs.slide_height.inches
        out_lines = [f"画布 {SW:.2f}×{SH:.2f} in，{len(prs.slides._sldIdLst)} 页"]
        issues_total = 0
        for idx, slide in enumerate(prs.slides, 1):
            shapes = list(slide.shapes)
            seg = [f"--- 第{idx}页 ({len(shapes)} 形状) ---"]
            issues = []
            boxes = []
            for shp in shapes:
                try:
                    L = shp.left.inches if shp.left is not None else None
                    T = shp.top.inches if shp.top is not None else None
                    W = shp.width.inches if shp.width is not None else None
                    H = shp.height.inches if shp.height is not None else None
                except Exception:
                    continue
                if L is None or T is None or W is None or H is None:
                    continue
                name = str(getattr(shp, "name", "") or "")
                txt = ""
                if shp.has_text_frame:
                    try:
                        txt = shp.text_frame.text.strip()[:24].replace("\n", " ")
                    except Exception:
                        pass
                tag = name or (txt or "shape")
                R, B = L + W, T + H
                # 越界
                if -m > L or -m > T or SW + m < R or SH + m < B:
                    issues.append(f"⚠ 越界 {tag}: L{L:.2f} T{T:.2f} R{R:.2f} B{B:.2f} (>画布{SW:.2f}x{SH:.2f})")
                boxes.append((L, T, R, B, tag))
            # 两两重叠（整页背景/大面积底板与文字的有意叠放、完全包含的层叠设计不算问题）
            _slide_area = max(1e-6, SW * SH)
            for i in range(len(boxes)):
                for j in range(i + 1, len(boxes)):
                    a, b = boxes[i], boxes[j]
                    area_a = (a[2] - a[0]) * (a[3] - a[1])
                    area_b = (b[2] - b[0]) * (b[3] - b[1])
                    if max(area_a, area_b) >= 0.6 * _slide_area:
                        continue  # 背景/底板：与内容是重叠设计，非缺陷
                    contains = ((a[0] <= b[0] and a[1] <= b[1] and a[2] >= b[2] and a[3] >= b[3])
                                or (b[0] <= a[0] and b[1] <= a[1] and b[2] >= a[2] and b[3] >= a[3]))
                    if contains:
                        continue  # 一方完全包含另一方：层叠设计
                    ox = min(a[2], b[2]) - max(a[0], b[0])
                    oy = min(a[3], b[3]) - max(a[1], b[1])
                    if ox > 0.08 and oy > 0.08:
                        # 计算重叠面积占比（相对较小者）
                        inter = ox * oy
                        smaller = min(area_a, area_b)
                        if smaller > 0 and inter / smaller > 0.2:
                            issues.append(f"⚠ 重叠 {a[4]} 与 {b[4]}（交叠 {ox:.2f}x{oy:.2f} in）")
            if issues:
                issues_total += len(issues)
                seg += issues[:8]
                if len(issues) > 8:
                    seg.append(f"  … 另 {len(issues)-8} 处")
            else:
                seg.append("  ✓ 无越界/重叠")
            out_lines.append("\n".join(seg))
        if issues_total == 0:
            out_lines.append("✅ 几何自检通过：无越界、无元素重叠。通过即可交付——观感差异属主观，不必反复渲染比对")
        else:
            out_lines.append(f"共 {issues_total} 处问题：按坐标改一次即可；仅当越界/重叠影响可读时才需要重排。")
        return "\n".join(out_lines)
    except Exception as e:
        return f"错误：版面检查失败: {e}"


# ═══ 矢量图表（ECharts 离线渲染） ═══════════════════════════════
_WT_PALETTE = {
    "": ["#5470c6", "#91cc75", "#fac858", "#ee6666", "#73c0de", "#3ba272"],
    "tech": ["#22c8ff", "#0ea5e9", "#38bdf8", "#818cf8", "#a78bfa", "#34d399"],
    "forest": ["#10b981", "#059669", "#34d399", "#84cc16", "#f59e0b", "#0ea5e9"],
}


def _chart_option(data, labels, series, kind, title, x_label, y_label, theme):
    """把友好输入转成 ECharts option（line/bar/area/pie/scatter）。"""
    kind = (kind or "line").lower()
    area = kind == "area"
    if area:
        kind = "line"
    opt = {"color": _WT_PALETTE.get(str(theme or "").lower(), _WT_PALETTE[""]),
           "grid": {"left": 72, "right": 32, "top": 64 if title else 40, "bottom": 56}}
    if title:
        opt["title"] = {"text": title, "left": "center"}
    if kind == "pie":
        vals = data
        if series and isinstance(series, list) and series and isinstance(series[0], dict):
            vals = series[0].get("data") or vals
        pdata = []
        for i, v in enumerate(vals or []):
            nm = labels[i] if labels and i < len(labels) else f"项{i + 1}"
            if isinstance(v, dict):
                pdata.append(v)
            else:
                pdata.append({"name": nm, "value": v})
        opt["tooltip"] = {"trigger": "item"}
        opt["legend"] = {"bottom": 8}
        opt["series"] = [{"type": "pie", "radius": ["38%", "64%"], "center": ["50%", "48%"],
                          "label": {"formatter": "{b}: {c} ({d}%)"}, "data": pdata}]
        opt.pop("grid", None)
        return opt

    def _xy(d):
        if d and isinstance(d[0], (list, tuple)) and len(d[0]) == 2:
            return [[p[0], p[1]] for p in d]
        return d

    srs = series if (series and isinstance(series, list)) else [{"name": title or "数据", "data": data}]
    x_type = "category" if labels else "value"
    opt["tooltip"] = {"trigger": "axis"}
    if len(srs) > 1:
        opt["legend"] = {"top": 6}
    opt["xAxis"] = {"type": x_type, "name": x_label or ""}
    if labels:
        opt["xAxis"]["data"] = labels
    opt["yAxis"] = {"type": "value", "name": y_label or ""}
    so = []
    for s in srs:
        nm = s.get("name", "") if isinstance(s, dict) else ""
        d = (s.get("data") if isinstance(s, dict) else s) or []
        item = {"name": nm, "type": ("scatter" if kind == "scatter" else kind), "data": _xy(d)}
        if kind == "line":
            item["smooth"] = True
            if area:
                item["areaStyle"] = {}
        so.append(item)
    opt["series"] = so
    return opt


@tool(
        {
            "type": "function",
            "function": {
                "name": "chart_render",
                "description": "数据 → 矢量图表（ECharts 离线渲染，出 PNG 或矢量 PDF）：line/bar/area/pie/scatter，可与文档同风格、PDF 内保持矢量",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "output": {"type": "string", "description": "输出绝对路径（.png/.jpg/.pdf；须在允许目录内）"},
                        "data": {"type": "array", "items": {}, "description": "数值数组（配 labels）或 [[x,y],...]（散点）；多系列请用 series"},
                        "labels": {"type": "array", "items": {"type": "string"}, "description": "可选：x 轴标签（饼图则为每项名称）"},
                        "series": {"type": "array", "items": {"type": "object"}, "description": "可选多系列：[{\"name\":\"A\",\"data\":[..]},...]"},
                        "kind": {"type": "string", "description": "line/bar/area/pie/scatter（默认 line）"},
                        "title": {"type": "string", "description": "图表标题（可选）"},
                        "x_label": {"type": "string", "description": "x 轴名称（可选）"},
                        "y_label": {"type": "string", "description": "y 轴名称（可选）"},
                        "width": {"type": "integer", "description": "画布宽 px（默认 1200）"},
                        "height": {"type": "integer", "description": "画布高 px（默认 675）"},
                        "scale": {"type": "integer", "description": "超采样 1-3（默认 2）"},
                        "theme": {"type": "string", "description": "可选配色：tech/forest（默认品牌蓝）"},
                    },
                    "required": ["output", "data"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='数据成图（矢量）',
    preactivate=(('画图', '数据图', '柱状图', '折线图', '饼图', '散点图', '可视化'),),
)
def chart_render(output, data, labels=None, series=None, kind="line", title="", x_label="", y_label="",
                 width=1200, height=675, scale=2, theme=""):
    """数据 → 矢量图表（ECharts）。返回产物路径/错误。"""
    if not str(output or "").strip():
        return "错误：output 必填"
    if not isinstance(data, list) and not series:
        return "错误：data 必须是数组（或提供 series）"
    out = permissions.resolve(output)
    if not out:
        return "错误：输出路径无效"
    low = out.lower()
    if not low.endswith((".png", ".jpg", ".jpeg", ".pdf")):
        out += ".png"
        low = out.lower()
    ok, reason = permissions.check_filesystem(out, write=True)
    if not ok:
        return reason
    try:
        opt = _chart_option(data if isinstance(data, list) else [], labels, series, kind, title, x_label, y_label, theme)
        w = int(width) or 1200
        h = int(height) or 675
        # 嵌入 <script> 前必须转义 '<'：json.dumps 不转义 '</script>'，否则标题/标签里的
        # `</script><script>…` 会注入可执行 JS（无沙箱 chromium 渲染）。
        opt_json = json.dumps(opt, ensure_ascii=False).replace("<", "\\u003c")
        if low.endswith(".pdf"):
            w_mm = round(w / 96 * 25.4, 2)
            h_mm = round(h / 96 * 25.4, 2)
            html = ("<!DOCTYPE html><html lang='zh'><head><meta charset='utf-8'>"
                    f"<style>html,body{{margin:0;background:#fff}}@page{{size:{w_mm}mm {h_mm}mm;margin:0}}"
                    f"#wtc{{width:{w}px;height:{h}px}}</style></head><body>"
                    f"<div id='wtc' class='wt-chart' style='width:{w}px;height:{h}px'>"
                    f"<script type='application/json'>{opt_json}</script></div></body></html>")
            return html_to_pdf(html=html, output=out, margin="0", css_page_size=True, title=title)
        html = ("<!DOCTYPE html><html lang='zh'><head><meta charset='utf-8'>"
                "<style>html,body{margin:0;background:#fff}</style></head><body>"
                f"<div id='wtc' class='wt-chart' style='width:{w}px;height:{h}px'>"
                f"<script type='application/json'>{opt_json}</script></div></body></html>")
        err = _html_to_png(html, out, w, h, clamp_int(scale or 2, 2, lo=1, hi=3), True)
        if err:
            return "错误：" + err
        sz = os.path.getsize(out)
        permissions.audit("chart_render", out, f"{sz} 字节")
        return f"已生成图表: {out}（{kind}，{w}x{h}，{sz / 1024:.0f} KB）"
    except Exception as e:
        return f"错误：图表生成失败: {e}"


# ═══ PDF 后处理套件（PyMuPDF） ══════════════════════════════════
def _hex_to_rgb01(h):
    s = str(h or "").lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    try:
        return tuple(int(s[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    except Exception:
        return (0.5, 0.5, 0.5)


def _parse_page_ranges(spec, total):
    pages = []
    for part in str(spec or "").replace("，", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, _, b = part.partition("-")
            try:
                a, b = int(a), int(b)
            except ValueError:
                continue
            pages.extend(range(max(1, a), min(total, b) + 1))
        else:
            try:
                pages.append(int(part))
            except ValueError:
                pass
    return [p for p in pages if 1 <= p <= total]


@tool(
        {
            "type": "function",
            "function": {
                "name": "pdf_toolkit",
                "description": "PDF 后处理套件：合并/拆分/水印/页码/压缩/加密/抽图/转图/目录书签/信息（PyMuPDF，无需外部程序）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "description": "merge/split/watermark/page_numbers/compress/encrypt/extract_images/to_images/set_toc/info"},
                        "path": {"type": "string", "description": "源 PDF（除 merge 外均需要）"},
                        "output": {"type": "string", "description": "输出文件（split/to_images/extract_images 为输出目录）"},
                        "paths": {"type": "array", "items": {"type": "string"}, "description": "merge：待合并 PDF 路径数组（按顺序）"},
                        "pages": {"type": "string", "description": "split：页码范围如 '1-3,5'（默认全部逐页）"},
                        "text": {"type": "string", "description": "watermark/page_numbers：文字（页码模板支持 {n} 与 {total}）"},
                        "password": {"type": "string", "description": "encrypt：用户打开口令"},
                        "owner_password": {"type": "string", "description": "encrypt：所有者口令（默认同用户口令）"},
                        "toc": {"type": "array", "items": {"type": "array"}, "description": "set_toc：[[层级, 标题, 页码], ...]"},
                        "dpi": {"type": "integer", "description": "to_images：DPI（默认 144）"},
                        "max_pages": {"type": "integer", "description": "to_images：最多页数（默认 50）"},
                        "fontsize": {"type": "number", "description": "watermark/page_numbers 字号（默认 12）"},
                        "opacity": {"type": "number", "description": "watermark 透明度 0-1（默认 0.18）"},
                        "rotate": {"type": "number", "description": "watermark 旋转角度（默认 45）"},
                        "color": {"type": "string", "description": "watermark/page_numbers 颜色（十六进制，默认 #8a97a8）"},
                        "position": {"type": "string", "description": "page_numbers：bottom-center/top-center（默认 bottom-center）"},
                    },
                    "required": ["action"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='PDF 后处理',
    preactivate=(('合并pdf', '拆分pdf', 'pdf水印', 'pdf页码', 'pdf加密', 'pdf压缩', 'pdf目录'),),
)
def pdf_toolkit(action, path="", output="", paths=None, pages="", text="", password="",
                owner_password="", toc=None, dpi=144, max_pages=50, fontsize=12,
                opacity=0.18, rotate=45, color="#8a97a8", position="bottom-center"):
    """PDF 后处理套件。返回结果说明/错误。"""
    act = str(action or "").strip().lower()
    try:
        import fitz  # PyMuPDF
    except Exception:
        try:
            import pymupdf as fitz
        except Exception:
            return "未安装 PyMuPDF，请先 pip_install PyMuPDF"
    try:
        def _open(p):
            sp = permissions.resolve(p)
            if not sp or not os.path.isfile(sp):
                raise RuntimeError(f"源文件不存在：{p}")
            okr, reasonr = permissions.check_filesystem(sp, write=False)
            if not okr:
                raise RuntimeError(reasonr)
            return fitz.open(sp)

        def _out(p):
            op = permissions.resolve(p)
            if not op:
                raise RuntimeError("输出路径无效")
            okw, reasonw = permissions.check_filesystem(op, write=True)
            if not okw:
                raise RuntimeError(reasonw)
            os.makedirs(os.path.dirname(op) or ".", exist_ok=True)
            return op

        def _save(doc, op, src, **kw):
            """保存 PDF：若输出==源文件（原地操作），先存临时文件再原子替换
            （PyMuPDF 不支持对已打开文件原地 save，旧实现在缺 output 时必然失败）。"""
            if os.path.abspath(op) == os.path.abspath(src):
                import tempfile
                fd, tmp = tempfile.mkstemp(dir=(os.path.dirname(op) or "."), suffix=".tmp.pdf")
                os.close(fd)
                try:
                    doc.save(tmp, **kw)
                    os.replace(tmp, op)
                finally:
                    if os.path.exists(tmp):
                        try:
                            os.unlink(tmp)
                        except OSError:
                            pass
            else:
                doc.save(op, **kw)

        if act == "info":
            with _open(path) as doc:
                md = doc.metadata or {}
                return f"页数：{doc.page_count}\n标题：{md.get('title') or '—'}\n作者：{md.get('author') or '—'}\n加密：{bool(doc.is_encrypted)}"
        if act == "merge":
            if not isinstance(paths, list) or len(paths) < 2:
                return "错误：merge 需要 paths（至少 2 个 PDF）"
            if not str(output or "").strip():
                return "错误：merge 需要 output"
            op = _out(output)
            merged = fitz.open()
            for p in paths:
                with _open(p) as _src:  # 源文档用完即关，避免句柄泄漏
                    merged.insert_pdf(_src)
            merged.save(op)
            merged.close()
            permissions.audit("pdf_toolkit", op, "merge")
            return f"已合并 {len(paths)} 个 PDF → {op}（{os.path.getsize(op) / 1024:.0f} KB）"
        if act == "split":
            doc = _open(path)
            outdir = permissions.resolve(output) if str(output or "").strip() else None
            if not outdir:
                return "错误：split 需要 output（目录）"
            os.makedirs(outdir, exist_ok=True)
            spec = pages or f"1-{doc.page_count}"
            stem = os.path.splitext(os.path.basename(permissions.resolve(path)))[0]
            made = 0
            if "," in spec or "-" in spec:
                # 每个逗号分段单独成文件
                for seg in str(spec).split(","):
                    seg = seg.strip()
                    if not seg:
                        continue
                    idxs = [i - 1 for i in _parse_page_ranges(seg, doc.page_count)]
                    if not idxs:
                        continue
                    nd = fitz.open()
                    for i in idxs:
                        nd.insert_pdf(doc, from_page=i, to_page=i)
                    fp = os.path.join(outdir, f"{stem}_{seg.replace('-', '_')}.pdf")
                    nd.save(fp)
                    nd.close()
                    made += 1
            else:
                for i in range(doc.page_count):
                    nd = fitz.open()
                    nd.insert_pdf(doc, from_page=i, to_page=i)
                    fp = os.path.join(outdir, f"{stem}_p{i + 1}.pdf")
                    nd.save(fp)
                    nd.close()
                    made += 1
            doc.close()
            permissions.audit("pdf_toolkit", outdir, f"split {made}")
            return f"已拆分 {made} 个文件 → {outdir}"
        if act in ("watermark", "page_numbers"):
            doc = _open(path)
            op = _out(output) if str(output or "").strip() else permissions.resolve(path)
            use_cjk = bool(re.search(r"[^\x00-\x7f]", str(text or "")))
            fname = "china-s" if use_cjk else "helv"
            col = _hex_to_rgb01(color)
            total = doc.page_count
            for i, page in enumerate(doc):
                if act == "watermark":
                    t = str(text or "DRAFT")
                    center = fitz.Point(page.rect.width / 2, page.rect.height / 2)
                    try:
                        mat = fitz.Matrix(1, 1).prerotate(float(rotate))
                        page.insert_text(center, t, fontsize=float(fontsize), fontname=fname,
                                         color=col, fill_opacity=float(opacity), morph=(center, mat))
                    except Exception:
                        page.insert_text(center, t, fontsize=float(fontsize), fontname=fname,
                                         color=col, fill_opacity=float(opacity))
                else:
                    t = (text or "{n} / {total}").replace("{n}", str(i + 1)).replace("{total}", str(total))
                    y = page.rect.height - 26 if position.startswith("bottom") else 20
                    page.insert_textbox(fitz.Rect(0, y, page.rect.width, y + 22), t,
                                        fontsize=float(fontsize), fontname=fname, color=col, align=1)
            _save(doc, op, path)
            doc.close()
            permissions.audit("pdf_toolkit", op, act)
            return f"已{'添加水印' if act == 'watermark' else '添加页码'} → {op}"
        if act == "compress":
            doc = _open(path)
            op = _out(output) if str(output or "").strip() else permissions.resolve(path)
            _save(doc, op, path, garbage=4, deflate=True, clean=True)
            doc.close()
            return f"已压缩 → {op}（{os.path.getsize(op) / 1024:.0f} KB）"
        if act == "encrypt":
            if not str(password or "").strip():
                return "错误：encrypt 需要 password"
            doc = _open(path)
            op = _out(output) if str(output or "").strip() else permissions.resolve(path)
            _save(doc, op, path, encryption=fitz.PDF_ENCRYPT_AES_256,
                  owner_pw=str(owner_password or password), user_pw=str(password))
            doc.close()
            permissions.audit("pdf_toolkit", op, "encrypt")
            return f"已加密 → {op}"
        if act == "extract_images":
            doc = _open(path)
            outdir = permissions.resolve(output) if str(output or "").strip() else None
            if not outdir:
                return "错误：extract_images 需要 output（目录）"
            os.makedirs(outdir, exist_ok=True)
            n = 0
            seen = set()
            for page in doc:
                for img in page.get_images(full=True):
                    xref = img[0]
                    if xref in seen:
                        continue
                    seen.add(xref)
                    info = doc.extract_image(xref)
                    fp = os.path.join(outdir, f"img_{xref}.{info.get('ext', 'png')}")
                    with open(fp, "wb") as f:
                        f.write(info["image"])
                    n += 1
            doc.close()
            return f"已导出 {n} 张图片 → {outdir}"
        if act == "to_images":
            doc = _open(path)
            outdir = permissions.resolve(output) if str(output or "").strip() else None
            if not outdir:
                return "错误：to_images 需要 output（目录）"
            os.makedirs(outdir, exist_ok=True)
            z = max(0.5, float(dpi) / 72.0)
            n = 0
            for i, page in enumerate(doc):
                if i >= int(max_pages):
                    break
                pix = page.get_pixmap(matrix=fitz.Matrix(z, z), alpha=False)
                pix.save(os.path.join(outdir, f"p{i + 1:02d}.png"))
                n += 1
            doc.close()
            return f"已导出 {n} 页图片 → {outdir}"
        if act == "set_toc":
            if not isinstance(toc, list) or not toc:
                return "错误：set_toc 需要 toc=[[层级,标题,页码],...]"
            doc = _open(path)
            op = _out(output) if str(output or "").strip() else permissions.resolve(path)
            doc.set_toc([[int(t[0]), str(t[1]), int(t[2])] for t in toc])
            _save(doc, op, path)
            doc.close()
            return f"已写入目录书签（{len(toc)} 条）→ {op}"
        return f"错误：未知 action：{action}"
    except Exception as e:
        return f"错误：PDF 处理失败: {e}"


# ═══ 设计工具（规范自检 / 模板 / 品牌套件） ═════════════════════
def _brand_path():
    base = permissions.WORKSPACE_DIR or _dc.WORKING_DIR or "."
    return os.path.join(base, ".wt_brand.json")


def _design_lint_html(html_text):
    body = str(html_text or "")
    colors = set(m.group(0).lower() for m in re.finditer(r"#[0-9a-fA-F]{3,8}\b", body))
    colors |= set(re.sub(r"\s+", "", m.group(0).lower()) for m in re.finditer(r"rgba?\([^)]*\)", body))
    sizes = set(m.group(1).strip() for m in re.finditer(r"font-size\s*:\s*([^;{}]+)", body, re.I))
    imgs = re.findall(r"<img\b[^>]*>", body, re.I)
    no_alt = [t for t in imgs if not re.search(r"\balt\s*=", t, re.I)]
    inline = len(re.findall(r"\bstyle\s*=\s*[\"']", body, re.I))
    lines = ["📐 设计规范自检", ""]
    def _mark(cond_ok, text):
        lines.append(("  ✅ " if cond_ok else "  ⚠ ") + text)
    _mark(len(colors) <= 6, f"主色调数量：{len(colors)}（建议 ≤6，现有点：{', '.join(sorted(colors)[:8]) or '—'}）")
    _mark(len(sizes) <= 6, f"字号层级：{len(sizes)}（建议 ≤6，现值：{', '.join(sorted(sizes)) or '—'}）")
    _mark(len(no_alt) == 0, f"图片缺 alt：{len(no_alt)} / {len(imgs)}（无障碍）")
    _mark("<title>" in body.lower(), "是否含 <title>（PDF 标题元数据）")
    _mark(inline <= 10, f"内联 style 数：{inline}（建议 ≤10，多用类）")
    if len(colors) > 6:
        lines.append("  → 建议：收敛为品牌主色 + 1 强调 + 中性灰阶。")
    if len(sizes) > 6:
        lines.append("  → 建议：正文/次级/标题 三档即可。")
    if no_alt:
        lines.append("  → 建议：为配图补 alt 文本。")
    return "\n".join(lines)


@tool(
        {
            "type": "function",
            "function": {
                "name": "design_kit",
                "description": "设计工具：lint=HTML 版式规范自检（配色/字号/alt/title/内联样式）；templates/template=列出/取用内置专业模板；brand-set/brand-get/brand-css=品牌套件（记忆品牌色/字体，供文档统一）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "description": "lint/templates/template/brand-set/brand-get/brand-css"},
                        "html": {"type": "string", "description": "lint：待检查的 HTML（与 path 二选一）"},
                        "path": {"type": "string", "description": "lint：待检查的 HTML 文件；template：输出文件（可选）"},
                        "name": {"type": "string", "description": "template：模板名（如 report/onepager/slide）"},
                        "data": {"type": "object", "description": "brand-set：品牌数据 {name, colors:[..], font, logo}"},
                    },
                    "required": ["action"],
                },
            },
        },
    groups=['📊 数据与文档'],
    phrases='设计规范自检与模板',
    preactivate=(('设计规范', '版式检查', '配色检查', '设计模板', '品牌套件'),),
)
def design_kit(action, html="", path="", name="", data=None):
    """设计工具：规范自检 / 模板 / 品牌套件。返回文本结果/错误。"""
    act = str(action or "").strip().lower()
    tdir = os.path.join(_RENDER_ASSETS_DIR, "templates")
    try:
        if act == "lint":
            content = str(html or "")
            if not content.strip() and str(path or "").strip():
                sp = permissions.resolve(path)
                if not sp or not os.path.isfile(sp):
                    return f"错误：文件不存在：{path}"
                with open(sp, encoding="utf-8", errors="replace") as f:
                    content = f.read(2_000_000)
            if not content.strip():
                return "错误：lint 需要 html 或 path"
            return _design_lint_html(content)
        if act == "templates":
            if not os.path.isdir(tdir):
                return "暂无内置模板"
            items = [f for f in sorted(os.listdir(tdir)) if f.endswith(".html")]
            desc = {"report.html": "多页报告（封面+章节+指标+表格+时间线）",
                    "onepager.html": "一页纸速览（指标+双栏+表格）",
                    "slide.html": "16:9 演示单页（供 html_to_ppt 逐页使用）"}
            return "内置模板：\n" + "\n".join(f"  • {i} — {desc.get(i, '')}" for i in items)
        if act == "template":
            fn = os.path.basename(str(name or "")).strip()
            if not fn.endswith(".html"):
                fn += ".html"
            fp = os.path.join(tdir, fn)
            if not os.path.isfile(fp):
                return f"错误：模板不存在：{name}（可用 design_kit action=templates 查看）"
            with open(fp, encoding="utf-8") as f:
                tpl = f.read()
            if str(path or "").strip() or str(html or "").strip():
                op = permissions.resolve(path or html)
                if not op:
                    return "错误：输出路径无效"
                ok, reason = permissions.check_filesystem(op, write=True)
                if not ok:
                    return reason
                os.makedirs(os.path.dirname(op) or ".", exist_ok=True)
                with open(op, "w", encoding="utf-8") as f:
                    f.write(tpl)
                return f"已写入模板副本 → {op}（替换 {{占位符}} 后即可渲染）"
            return tpl
        if act == "brand-set":
            if not isinstance(data, dict) or not data:
                return "错误：brand-set 需要 data（如 {name,colors,font,logo}）"
            with open(_brand_path(), "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            return f"已保存品牌套件（{', '.join(data.keys())}）"
        if act == "brand-get":
            bp = _brand_path()
            if not os.path.isfile(bp):
                return "尚未设置品牌套件（用 design_kit action=brand-set data={...}）"
            with open(bp, encoding="utf-8") as f:
                return "品牌套件：\n" + json.dumps(json.load(f), ensure_ascii=False, indent=2)
        if act == "brand-css":
            bp = _brand_path()
            if not os.path.isfile(bp):
                return "尚未设置品牌套件"
            with open(bp, encoding="utf-8") as f:
                b = json.load(f)
            colors = b.get("colors") or []
            css = [":root {"]
            if colors:
                css.append(f"  --wt-brand: {colors[0]};")
                if len(colors) > 1:
                    css.append(f"  --wt-accent: {colors[1]};")
            if b.get("font"):
                css.append(f"  --wt-font: \"{b['font']}\", \"Microsoft YaHei\", sans-serif;")
            css.append("}")
            if b.get("logo"):
                css.append(f".wt-cover img {{ content: url('{b['logo']}'); }}")
            return "\n".join(css)
        return f"错误：未知 action：{action}"
    except Exception as e:
        return f"错误：design_kit 失败: {e}"


__all__ = ['database_query_mysql', 'database_query_postgres', 'read_excel', 'epub_read', 'mobi_read', 'doc_read', 'doc_extract', 'doc_tables', 'docx_outline', 'docx_build', 'docx_check', 'msg_read', 'archive_list', 'write_excel', 'xlsx_edit', 'chart_data', 'database_query', 'database_execute', 'pdf_extract', 'pdf_create', 'pdf_visual_check', 'docx_read', 'docx_edit', 'pptx_read', 'pptx_create', 'html_render', 'html_to_ppt', 'html_to_pdf', 'ppt_layout_check', 'secret_store', 'kv_store', 'create_doc', 'chart_render', 'pdf_toolkit', 'design_kit']
