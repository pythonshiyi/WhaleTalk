"""网络工具：共享 httpx 客户端、安全请求/流式请求（含逐跳 SSRF 校验）。

从 deepseek_client.py 中拆出，供搜索/抓取/API 调用等联网工具复用。
"""
import atexit
import re
import threading

import httpx

from security import _safe_url

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

FETCH_URL_TIMEOUT = 10

_CHARSET_RE = re.compile(r"charset\s*=\s*[\"']?([\w.:-]+)", re.I)
_META_CHARSET_RE = re.compile(rb"<meta[^>]+charset\s*=\s*[\"']?\s*([\w.:-]+)", re.I)
_BOMS = (
    (b"\xff\xfe\x00\x00", "utf-32"),
    (b"\x00\x00\xfe\xff", "utf-32"),
    (b"\xef\xbb\xbf", "utf-8-sig"),
    (b"\xff\xfe", "utf-16"),
    (b"\xfe\xff", "utf-16"),
)


def sniff_charset(raw: bytes, content_type: str = "") -> str:
    """声明编码：Content-Type 的 charset 参数（不受后续参数干扰）→ HTML <meta charset> → 空串。"""
    m = _CHARSET_RE.search(str(content_type or ""))
    if m:
        return m.group(1).strip()
    m2 = _META_CHARSET_RE.search(bytes(raw or b"")[:4096])
    if m2:
        return m2.group(1).decode("ascii", "ignore").strip()
    return ""


def decode_bytes(raw, content_type: str = "") -> str:
    """字节 → 文本（全项目统一编码口径）：BOM → 声明 charset → utf-8 → gb18030 → latin-1 → utf-8 替换。

    修复两类边缘：Content-Type 带多参数时旧 `split("charset=")[-1]` 取到整段尾巴；
    无声明但页面自带 `<meta charset=gbk>` / UTF-16 BOM 时旧顺序会落成乱码。
    """
    if not raw:
        return ""
    if isinstance(raw, str):
        return raw
    b = bytes(raw)
    for bom, enc in _BOMS:
        if b.startswith(bom):
            try:
                return b.decode(enc)
            except UnicodeDecodeError:  # silent-except: BOM 与内容不符则继续走常规候选编码
                break
    declared = sniff_charset(b, content_type)
    for enc in (declared, "utf-8", "gb18030", "latin-1"):
        if not enc:
            continue
        try:
            return b.decode(enc)
        except (LookupError, UnicodeDecodeError):  # silent-except: 依次尝试候选编码，全部失败才兜底替换
            continue
    return b.decode("utf-8", errors="replace")

_HTTP_CLIENT = None
_HTTP_CLIENT_LOCK = threading.Lock()
_HTTP_CLIENT_SHUTDOWN = False


def _shutdown_http_client():
    """退出时关闭连接池（防止句柄滞留）。持锁：与后台工具线程的 get() 互斥。

    先置关闭标记再 close，避免退出过程中后台线程在 close 后重建新客户端。
    """
    global _HTTP_CLIENT, _HTTP_CLIENT_SHUTDOWN
    with _HTTP_CLIENT_LOCK:
        _HTTP_CLIENT_SHUTDOWN = True
        if _HTTP_CLIENT is not None:
            try:
                _HTTP_CLIENT.close()
            except Exception:
                pass
            _HTTP_CLIENT = None


atexit.register(_shutdown_http_client)


def _http_client():
    """模块级复用 httpx.Client（线程安全）：联网工具不再每次新建连接池，
    省掉每次调用的 TCP+TLS 握手（50-300ms/次）。"""
    global _HTTP_CLIENT
    with _HTTP_CLIENT_LOCK:
        if _HTTP_CLIENT_SHUTDOWN:
            raise RuntimeError("HTTP client is shutting down")
        if _HTTP_CLIENT is None:
            _HTTP_CLIENT = httpx.Client(
                # 默认不自动跟随重定向：跟随会绕过逐跳 SSRF 校验（用户可配的
                # webhook/WebDAV 等被 302 到内网）。需重定向的路径统一走
                # `_safe_request`/`_safe_stream`（逐跳校验后手动跟随）。
                follow_redirects=False,
                headers={"User-Agent": DEFAULT_UA},
                limits=httpx.Limits(max_keepalive_connections=8, max_connections=16),
                timeout=FETCH_URL_TIMEOUT,
            )
        return _HTTP_CLIENT


def _safe_redirect_url(current, location, allow_loopback=True):
    """拼接重定向 URL 并做 SSRF 校验；非法返回 None。"""
    try:
        next_url = str(httpx.URL(current).join(location))
    except Exception:
        return None
    if _safe_url(next_url, allow_loopback=allow_loopback):
        return None
    return next_url



