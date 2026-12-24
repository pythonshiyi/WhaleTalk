"""web_crawl：面向检索的模板化增量采集（单源闭环 → 配置驱动泛化）。

分层与能力协议一致：
- 配置层（用户）：信源清单 / 限速 / 健康阈值 → data/web_crawl/sources.json（覆盖内置默认）
- 参数层（单次调用）：crawl(source=, force=, limit=) · search(query=, source=, days=, limit=)
- 硬边界（代码）：正文质量门、URL 归一化、SimHash 近重复、限速与退避、自动暂停
"""
from .config import (
    DEFAULT_CONFIG,
    DEFAULT_SOURCES,
    data_dir,
    db_path,
    load_config,
    resolve_sources,
    snapshot_dir,
)
from .crawl import run_once, search_index
from .health import evaluate_health, health_report

__all__ = [
    "DEFAULT_CONFIG",
    "DEFAULT_SOURCES",
    "data_dir",
    "db_path",
    "load_config",
    "resolve_sources",
    "snapshot_dir",
    "run_once",
    "search_index",
    "evaluate_health",
    "health_report",
]
