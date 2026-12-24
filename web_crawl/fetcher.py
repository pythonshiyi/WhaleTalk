"""出口层：每域名令牌桶限速 + robots.txt 检查 + 指数退避重试 + 可选代理兜底。

复用项（不重复造轮子）：
- 取内容走 deepseek_client._fetch_url_raw：自带 SSRF 底线（security._safe_url / _safe_stream）、
  500KB 上限、编码自适应（utf-8 / gb18030）——与内置 fetch_url 同一出口规则；
- 代理兜底走 fetch_blocked（按需加载的扩展，不进默认启用集），且只在源配置显式 use_blocked 时使用。
"""
from __future__ import annotations

import logging
import random
import threading
import time
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

logger = logging.getLogger("web_crawl.fetcher")

_BLOCKED_MARKERS = ("429", "503", "too many requests", "forbidden", "captcha", "验证码", "访问过于频繁", "访问频繁")
_SSRF_REJECT_MARKERS = ("内网", "回环", "本地", "元数据", "保留", "不允许", "非法", "仅支持", "ssrf", "localhost")
# 明确的客户端错误重试无意义（只会放大请求量与耗时）
_NON_RETRYABLE_MARKERS = ("HTTP Error 400", "HTTP Error 404", "HTTP Error 410", "HTTP Error 451")


class RateLimiter:
    """每域名独立节拍：下一次允许请求的时刻 = max(now, 上次预约) + 1/rps。"""

    def __init__(self, clock=time.monotonic, sleep=time.sleep):
        self._clock = clock
        self._sleep = sleep
        self._next: dict[str, float] = {}
        self._lock = threading.Lock()

    def wait(self, url: str, rps: float):
        if not rps or rps <= 0:
            return
        host = (urlsplit(url).netloc or "").lower()
        if not host:
            return
        with self._lock:
            now = self._clock()
            due = self._next.get(host, 0.0)
            delay = max(0.0, due - now)
            self._next[host] = max(now, due) + 1.0 / float(rps)
        if delay > 0:
            self._sleep(delay)


_LIMITER = RateLimiter()
# origin → (RobotFileParser | None, 过期时刻)；过期后重新抓取，避免永久缓存
_ROBOTS_CACHE: dict[str, tuple[RobotFileParser | None, float]] = {}
_ROBOTS_LOCK = threading.Lock()


def reset_limiter_cache():
    """测试辅助：清空全局限速与 robots 缓存。"""
    global _LIMITER
    _LIMITER = RateLimiter()
    with _ROBOTS_LOCK:
        _ROBOTS_CACHE.clear()


def _raw_fetch(url: str, request_cfg: dict | None = None) -> str:
    """统一出口：把配置里的 UA 与超时透传给 _fetch_url_raw（_safe_stream 逐跳 SSRF 校验）。"""
    import deepseek_client as dc
    cfg = request_cfg or {}
    ua = str(cfg.get("user_agent") or "").strip()
    headers = {"User-Agent": ua} if ua else None
    timeout = cfg.get("timeout")
    try:
        timeout = float(timeout) if timeout is not None else None
    except (TypeError, ValueError):
        timeout = None
    if headers is None and timeout is None:
        return str(dc._fetch_url_raw(url) or "")
    return str(dc._fetch_url_raw(url, headers=headers, timeout=timeout) or "")


def _is_error(text: str) -> bool:
    return str(text or "").startswith("错误")


def is_blocked_error(text: str) -> bool:
    low = str(text or "").lower()
    return any(m in low for m in _BLOCKED_MARKERS)


def is_ssrf_reject(text: str) -> bool:
    low = str(text or "").lower()
    return any(m in low for m in _SSRF_REJECT_MARKERS)


def robots_allowed(url: str, request_cfg: dict) -> tuple[bool, str]:
    """检查 robots.txt。返回 (允许?, 原因)。robots 不可达时放行（与业界通行做法一致，记日志）。

    判定按 origin 缓存并带 TTL：正常响应（含 404/410 无 robots）缓存 robots_ttl_minutes，
    不可达缓存 robots_unreachable_ttl_minutes；过期自动重新抓取。
    """
    if not request_cfg.get("respect_robots", True):
        return True, ""
    parts = urlsplit(url)
    if not parts.scheme or not parts.netloc:
        return False, "URL 不合法"
    origin = f"{parts.scheme}://{parts.netloc}"
    key = origin.lower()
    ttl_ok = float(request_cfg.get("robots_ttl_minutes", 60) or 60) * 60
    ttl_bad = float(request_cfg.get("robots_unreachable_ttl_minutes", 10) or 10) * 60
    now = time.time()
    with _ROBOTS_LOCK:
        entry = _ROBOTS_CACHE.get(key)
    if entry is not None and now < entry[1]:
        cached = entry[0]
    else:
        text = _raw_fetch(origin + "/robots.txt", request_cfg)
        is_err = _is_error(text)
        rp = None
        if not is_err and text.strip():
            rp = RobotFileParser()
            rp.parse(text.splitlines())
        elif is_err and "404" not in text and "410" not in text:
            logger.info("robots.txt 不可达（按放行处理并短缓存）：%s → %s", key, str(text)[:120])
        normal = (not is_err) or "404" in text or "410" in text
        ttl = ttl_ok if normal else ttl_bad
        with _ROBOTS_LOCK:
            _ROBOTS_CACHE[key] = (rp, now + ttl)
        cached = rp
    if cached is None:
        return True, ""
    try:
        ok = cached.can_fetch(str(request_cfg.get("bot_name") or "WhaleTalkBot"), url)
    except Exception:  # noqa: BLE001 robots 解析异常不应阻断整轮，按放行处理并留痕
        logger.exception("robots.txt 判定异常（按放行处理）：%s", url)
        return True, ""
    return (True, "") if ok else (False, "robots.txt 禁止抓取")


def fetch_text(url: str, request_cfg: dict, *, limiter: RateLimiter | None = None,
               sleep=time.sleep) -> dict:
    """抓取 URL 文本（带重试/退避/限速）。返回 {ok,text,error,attempts,latency_ms,blocked,robots_denied}。"""
    cfg = request_cfg or {}
    out = {"ok": False, "text": "", "error": "", "attempts": 0, "latency_ms": 0,
           "blocked": False, "robots_denied": False}
    if not str(url or "").startswith(("http://", "https://")):
        out["error"] = "URL 必须是 http(s)"
        return out
    allowed, reason = robots_allowed(url, cfg)
    if not allowed:
        out["error"] = reason
        out["robots_denied"] = True
        return out

    rps = float(cfg.get("rps", 1.0) or 0)
    max_retries = max(0, int(cfg.get("max_retries", 2) or 0))
    backoff_base = float(cfg.get("backoff_base", 1.5) or 1.5)
    blocked_base = float(cfg.get("blocked_backoff_base", 5.0) or 5.0)
    lim = limiter or _LIMITER
    last_err = ""
    last_blocked = False
    latencies = []

    for attempt in range(max_retries + 1):
        lim.wait(url, rps)
        t0 = time.monotonic()
        text = _raw_fetch(url, cfg)
        latency_ms = int((time.monotonic() - t0) * 1000)
        latencies.append(latency_ms)
        out["attempts"] += 1
        if text and not _is_error(text):
            out.update(ok=True, text=text, latency_ms=latency_ms, attempts=attempt + 1)
            return out
        last_err = text or "错误：空响应"
        if is_ssrf_reject(last_err) or any(m in last_err for m in _NON_RETRYABLE_MARKERS):
            break
        last_blocked = is_blocked_error(last_err)
        if attempt < max_retries:
            base = blocked_base if last_blocked else backoff_base
            sleep(base * (2 ** attempt) + random.uniform(0, 0.3))

    # 直连耗尽：仅在源配置显式开启时走 fetch_blocked 代理兜底
    if cfg.get("use_blocked") and not is_ssrf_reject(last_err):
        try:
            from fetch_blocked import fetch_blocked
            text = str(fetch_blocked(url) or "")
            out["attempts"] += 1
            if text and not _is_error(text):
                out.update(ok=True, text=text, error="", attempts=out["attempts"],
                           latency_ms=latencies[-1] if latencies else 0)
                return out
            last_err = text or last_err
            last_blocked = is_blocked_error(last_err)
        except Exception as e:  # noqa: BLE001 扩展缺失/异常只降级为直连失败
            logger.info("fetch_blocked 兜底不可用：%s", e)
            last_err = f"{last_err}（代理兜底不可用：{e}）"

    out["error"] = last_err
    out["blocked"] = bool(last_blocked)
    out["latency_ms"] = int(sum(latencies) / len(latencies)) if latencies else 0
    return out
