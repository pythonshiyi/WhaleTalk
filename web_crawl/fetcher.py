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
_ROBOTS_CACHE: dict[str, RobotFileParser | None] = {}
_ROBOTS_LOCK = threading.Lock()


def reset_limiter_cache():
    """测试辅助：清空全局限速与 robots 缓存。"""
    global _LIMITER
    _LIMITER = RateLimiter()
    with _ROBOTS_LOCK:
        _ROBOTS_CACHE.clear()


def _raw_fetch(url: str) -> str:
    import deepseek_client as dc
    return str(dc._fetch_url_raw(url) or "")


def _is_error(text: str) -> bool:
    return str(text or "").startswith("错误")


def is_blocked_error(text: str) -> bool:
    low = str(text or "").lower()
    return any(m in low for m in _BLOCKED_MARKERS)


def is_ssrf_reject(text: str) -> bool:
    low = str(text or "").lower()
    return any(m in low for m in _SSRF_REJECT_MARKERS)


def robots_allowed(url: str, request_cfg: dict) -> tuple[bool, str]:
    """检查 robots.txt。返回 (允许?, 原因)。robots 不可达时放行（与业界通行做法一致，记日志）。"""
    if not request_cfg.get("respect_robots", True):
        return True, ""
    parts = urlsplit(url)
    if not parts.scheme or not parts.netloc:
        return False, "URL 不合法"
    origin = f"{parts.scheme}://{parts.netloc}"
    key = origin.lower()
    with _ROBOTS_LOCK:
        cached = _ROBOTS_CACHE.get(key, "__miss__")
    if cached == "__miss__":
        text = _raw_fetch(origin + "/robots.txt")
        rp = None
        if not _is_error(text) and text.strip():
            rp = RobotFileParser()
            rp.parse(text.splitlines())
        elif _is_error(text) and "404" not in text and "410" not in text:
            logger.info("robots.txt 不可达（按放行处理）：%s → %s", key, str(text)[:120])
        with _ROBOTS_LOCK:
            _ROBOTS_CACHE[key] = rp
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
        text = _raw_fetch(url)
        latency_ms = int((time.monotonic() - t0) * 1000)
        latencies.append(latency_ms)
        out["attempts"] += 1
        if text and not _is_error(text):
            out.update(ok=True, text=text, latency_ms=latency_ms, attempts=attempt + 1)
            return out
        last_err = text or "错误：空响应"
        if is_ssrf_reject(last_err):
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
