"""显式 Runtime 对象：启动时解析一次路径与运行环境，避免模块级可变全局四处漂移。

设计目标（第 4 轮 B 第一步）：
- 所有数据目录/配置/数据库路径由 Runtime 统一给出，可被测试显式配置；
- 保持与既有 api_server 解析规则一致（WHALETALK_DATA_DIR → <base>/data 可写 → ~/Documents/WhaleTalk）；
- 线程安全单例：get_runtime() / configure_runtime() / reset_runtime()。

本模块只依赖标准库，可被 storage / jobs / api 子包直接导入，不反向依赖 api_server。
"""
from __future__ import annotations

import os
import threading
from dataclasses import dataclass

_DEFAULT_BASE = os.path.dirname(os.path.abspath(__file__))


def _writable_dir(path: str) -> bool:
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".wtest")
        with open(probe, "w", encoding="utf-8") as f:
            f.write("ok")
        os.remove(probe)
        return True
    except Exception:
        return False


def resolve_data_dir(base_dir: str | None = None) -> str:
    """与 api_server._resolve_data_dir 相同口径：env → <base>/data（可写）→ ~/Documents/WhaleTalk。"""
    base = os.path.abspath(base_dir or _DEFAULT_BASE)
    env_dir = os.environ.get("WHALETALK_DATA_DIR", "").strip()
    if env_dir:
        try:
            os.makedirs(env_dir, exist_ok=True)
            return os.path.abspath(env_dir)
        except Exception:  # silent-except: env 目录不可写时回退默认目录
            pass
    preferred = os.path.join(base, "data")
    if _writable_dir(preferred):
        return preferred
    return os.path.join(os.path.expanduser("~"), "Documents", "WhaleTalk")


def resolve_config_path(base_dir: str | None = None) -> str:
    base = os.path.abspath(base_dir or _DEFAULT_BASE)
    env_cfg = os.environ.get("WHALETALK_CONFIG", "").strip()
    return os.path.abspath(env_cfg) if env_cfg else os.path.join(base, "config.json")


@dataclass(frozen=True)
class Runtime:
    base_dir: str
    data_dir: str
    config_path: str
    history_dir: str
    sessions_dir: str
    workspace_dir: str
    jobs_dir: str
    storage_db: str
    archives_dir: str
    logs_dir: str
    undo_dir: str
    uploads_dir: str
    task_plans_dir: str
    stream_jobs_dir: str
    kv_dir: str

    @classmethod
    def create(
        cls,
        base_dir: str | None = None,
        data_dir: str | None = None,
        config_path: str | None = None,
    ) -> "Runtime":
        base = os.path.abspath(base_dir or _DEFAULT_BASE)
        data = os.path.abspath(data_dir) if data_dir else resolve_data_dir(base)
        cfg = os.path.abspath(config_path) if config_path else resolve_config_path(base)
        return cls(
            base_dir=base,
            data_dir=data,
            config_path=cfg,
            history_dir=os.path.join(data, "history"),
            sessions_dir=os.path.join(data, "history", "sessions"),
            workspace_dir=os.path.join(data, "workspace"),
            jobs_dir=os.path.join(data, "jobs"),
            storage_db=os.path.join(data, "whaletalk.db"),
            archives_dir=os.path.join(data, "archives"),
            logs_dir=os.path.join(data, "logs"),
            undo_dir=os.path.join(data, "undo"),
            uploads_dir=os.path.join(data, "uploads"),
            task_plans_dir=os.path.join(data, "task_plans"),
            stream_jobs_dir=os.path.join(data, "stream_jobs"),
            kv_dir=os.path.join(data, "kv_cache"),
        )

    def ensure_dirs(self) -> None:
        for p in (self.data_dir, self.history_dir, self.sessions_dir, self.workspace_dir, self.logs_dir, self.jobs_dir, self.undo_dir, self.uploads_dir, self.archives_dir, self.task_plans_dir, self.stream_jobs_dir):
            try:
                os.makedirs(p, exist_ok=True)
            except Exception:  # silent-except: 创建目录失败不影响调用方继续执行
                pass


_RUNTIME_LOCK = threading.RLock()
_RUNTIME: Runtime | None = None


def configure_runtime(
    runtime: Runtime | None = None,
    *,
    base_dir: str | None = None,
    data_dir: str | None = None,
    config_path: str | None = None,
) -> Runtime:
    """显式配置并返回 Runtime（启动时调用一次；测试可用于隔离数据目录）。"""
    global _RUNTIME
    rt = runtime if runtime is not None else Runtime.create(
        base_dir=base_dir, data_dir=data_dir, config_path=config_path
    )
    with _RUNTIME_LOCK:
        _RUNTIME = rt
    return rt


def get_runtime() -> Runtime:
    if _RUNTIME is None:
        return configure_runtime()
    return _RUNTIME


def reset_runtime() -> None:
    """仅测试/嵌入场景使用：清空已配置 Runtime。"""
    global _RUNTIME
    with _RUNTIME_LOCK:
        _RUNTIME = None
