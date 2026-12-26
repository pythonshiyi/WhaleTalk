# -*- coding: utf-8 -*-
"""织网者基础工具：文本规范化、cookie 解析、域名匹配（无项目内部依赖）。"""
from __future__ import annotations

import json
import re
from urllib.parse import urlparse


UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


BLOCK_HINTS = (
    "验证码", "人机验证", "安全验证", "请完成验证", "滑动验证", "访问过于频繁",
    "访问受限", "captcha", "access denied", "too many requests", "forbidden",
    "just a moment", "cf-chl",
)


def norm_text(s):
    return re.sub(r"\s+", " ", str(s or "")).strip()


def page_title(html):
    m = re.search(r"<title[^>]*>(.*?)</title>", str(html or ""), re.S | re.I)
    return norm_text(m.group(1)) if m else ""


def parse_cookie_header(text):
    """把 "a=1; b=2" 解析成 dict。"""
    out = {}
    for part in str(text or "").split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        k, _, v = part.partition("=")
        k = k.strip()
        if k:
            out[k] = v.strip()
    return out


def parse_netscape_cookies(text):
    """解析 Netscape cookies.txt（7 列 tab 分隔，支持 #HttpOnly_ 前缀）。"""
    out = {}
    for line in str(text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_"):]
        elif line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) >= 7:
            name = parts[5].strip()
            if name:
                out[name] = parts[6].strip()
    return out


def cookie_expiries(raw):
    """从浏览器导出的 cookie 数组（expirationDate）或 Netscape cookies.txt 提取 name->过期时间戳（秒）。"""
    out = {}
    if raw is None:
        return out
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return out
        if s[:1] == "[":
            try:
                raw = json.loads(s)
            except ValueError:
                raw = None
        if isinstance(raw, str) and ("\n" in s or "\t" in s):
            for line in s.splitlines():
                line = line.strip()
                if not line:
                    continue
                if line.startswith("#HttpOnly_"):
                    line = line[len("#HttpOnly_"):]
                elif line.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) >= 7:
                    name = parts[5].strip()
                    exp = parts[4].strip()
                    if name and exp.lstrip("-").isdigit():
                        try:
                            val = float(exp)
                        except ValueError:
                            continue
                        if val > 0:
                            out[name] = val
            return out
    if isinstance(raw, dict):
        return out
    if isinstance(raw, list):
        for c in raw:
            if not isinstance(c, dict):
                continue
            name = str(c.get("name") or "").strip()
            if not name:
                continue
            exp = None
            for k in ("expirationDate", "expires", "expiry", "expiration"):
                if c.get(k) is not None:
                    try:
                        exp = float(c[k])
                    except (TypeError, ValueError):
                        continue
                    break
            if exp is not None and exp > 0:
                if exp > 1e12:  # 毫秒时间戳
                    exp /= 1000.0
                out[name] = exp
    return out


def normalize_cookies(raw):
    """统一收口：支持 cookie 头字符串 / cookie 数组（浏览器导出）/ dict / JSON 文本 / Netscape cookies.txt。"""
    if raw is None:
        return {}
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return {}
        if s[:1] in ("{", "["):
            try:
                raw = json.loads(s)
            except ValueError:
                return parse_cookie_header(s)
        elif "\n" in s or "\t" in s:
            parsed = parse_netscape_cookies(s)
            if parsed:
                return parsed
            return parse_cookie_header(s)
        else:
            return parse_cookie_header(s)
    if isinstance(raw, dict):
        return {str(k): str(v) for k, v in raw.items() if str(k)}
    out = {}
    if isinstance(raw, list):
        for c in raw:
            if isinstance(c, dict) and c.get("name"):
                out[str(c["name"])] = str(c.get("value", ""))
    return out


_SAFE_SCHEMES = ("http", "https")


def host_of(url):
    try:
        return str(urlparse(str(url or "")).hostname or "").lower()
    except ValueError:
        return ""


def host_matches_domains(host, domains):
    host = str(host or "").strip().lower().rstrip(".")
    if not host:
        return False
    for d in normalize_domains(domains):
        if d == "*":
            return True
        if d.startswith("*."):
            base = d[2:]
            if base and host.endswith("." + base):
                return True
        elif host == d or host.endswith("." + d):
            return True
    return False


def normalize_proxy_url(raw):
    """校验代理地址，仅支持 http/https 代理；返回 (normalized, error)。"""
    s = str(raw or "").strip()
    if not s:
        return "", ""
    if len(s) > 500:
        return "", "代理地址过长（≤500）"
    if any(ch in s for ch in ("\r", "\n")):
        return "", "代理地址含非法字符"
    try:
        u = urlparse(s)
    except ValueError:
        return "", "代理地址解析失败"
    if str(u.scheme or "").lower() not in ("http", "https"):
        return "", "代理地址必须以 http:// 或 https:// 开头"
    if not u.hostname:
        return "", "代理地址缺少主机名"
    return s, ""


def normalize_domains(raw):
    if raw is None:
        return []
    if isinstance(raw, str):
        parts = re.split(r"[,;\s]+", raw)
    elif isinstance(raw, (list, tuple, set)):
        parts = [str(x) for x in raw]
    else:
        parts = [str(raw)]
    out = []
    for p in parts:
        s = str(p or "").strip().lower()
        if not s:
            continue
        if "://" in s:
            try:
                s = str(urlparse(s).hostname or "").lower()
            except ValueError:
                continue
        s = s.split("/")[0].rstrip(".")
        if s and s not in out:
            out.append(s)
    return out[:30]
