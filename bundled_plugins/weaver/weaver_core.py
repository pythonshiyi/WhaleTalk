# -*- coding: utf-8 -*-
"""织网者采集核心（兼容门面）。

实际实现按职责拆分在：
- weaver_util.py：基础文本/cookie/域名工具
- weaver_auth.py：登录态档案（域名绑定、加密、审计）
- weaver_store.py：配方/运行/结果/快照/断点 SQLite 存储
- weaver_fetch.py：URL 安全校验、robots/限速、取数阶梯、Playwright、fetch
- weaver_extract.py：候选求值、转换管道、发现、自愈、质量、校验、diff、JSON API 抽取

本文件保留旧的 `import weaver_core as core` 用法（重新导出所有符号）。
"""
from __future__ import annotations

import importlib as _importlib

_MODULE_NAMES = (
    "weaver_util", "weaver_auth", "weaver_store", "weaver_extract", "weaver_fetch",
)
_SKIP_EXPORT = {
    "json", "os", "re", "sys", "time", "threading", "hashlib", "ipaddress",
    "socket", "sqlite3", "uuid", "datetime", "urlparse", "urljoin",
    "annotations", "_importlib",
}

for _mn in _MODULE_NAMES:
    _m = _importlib.import_module(_mn)
    for _k, _v in vars(_m).items():
        if _k.startswith("__") or _k in _SKIP_EXPORT:
            continue
        globals()[_k] = _v

del _mn, _m, _k, _v
