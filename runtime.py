"""显式 Runtime 对象：启动时解析一次路径与运行环境，避免模块级可变全局四处漂移。

设计目标（第 4 轮 B 第一步）：
- 所有数据目录/配置/数据库路径由 Runtime 统一给出，可被测试显式配置；
- 解析口径：
    1) env WHALETALK_DATA_DIR / WHALETALK_CONFIG 显式指定（最高优先）；
    2) 安装版（程序目录存在 `.installed` 标记，由 Inno Setup 安装包写入）：
       用户数据与配置落在 %LOCALAPPDATA%\\WhaleTalk\\（程序文件与用户数据分离，
       装到只读目录也能正常写配置/会话）；首次启动把旧 `<base>/data`、
       `<base>/config.json`、`~/Documents/WhaleTalk` 中的数据**复制**过来（不删旧数据）；
    3) 便携版 / 源码运行：默认 `<base>/data`（可写）与 `<base>/config.json`（数据随程序走）；
    4) 只读盘回退 `~/Documents/WhaleTalk`。
- 线程安全单例：get_runtime() / configure_runtime() / reset_runtime()。

本模块只依赖标准库，可被 storage / jobs / api 子包直接导入，不反向依赖 api_server。
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import time
from dataclasses import dataclass

_DEFAULT_BASE = os.path.dirname(os.path.abspath(__file__))
logger = logging.getLogger("runtime")

# 安装版标记（Inno Setup 安装包写入 {app}\.installed）；存在即启用「程序/数据分离」布局
INSTALLED_MARKER = ".installed"
# 迁移哨兵（放在安装版根目录）：无论本次是否真的复制了数据，只尝试一次，
# 避免用户日后主动删除新目录数据又被旧目录「复活」。
MIGRATION_SENTINEL = ".migration_done"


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


def installed_root() -> str:
    """安装版的用户数据根目录：%LOCALAPPDATA%\\WhaleTalk（非 Windows 用 XDG data 目录）。"""
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        return os.path.join(local, "WhaleTalk")
    if os.name == "nt":
        return os.path.join(os.path.expanduser("~"), "AppData", "Local", "WhaleTalk")
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    base = xdg or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "WhaleTalk")


def is_installed(base_dir: str | None = None) -> bool:
    """程序目录是否存在安装版标记 `.installed`。"""
    base = os.path.abspath(base_dir or _DEFAULT_BASE)
    return os.path.isfile(os.path.join(base, INSTALLED_MARKER))


def _legacy_data_dirs(base: str) -> list[str]:
    """安装版可迁移的旧数据目录（按优先级）：程序旁 data/ → 文档目录。"""
    return [
        os.path.join(base, "data"),
        os.path.join(os.path.expanduser("~"), "Documents", "WhaleTalk"),
    ]


def _legacy_config_paths(base: str) -> list[str]:
    """安装版可迁移的旧配置路径（按优先级）：程序旁 config.json → 文档目录。"""
    return [
        os.path.join(base, "config.json"),
        os.path.join(os.path.expanduser("~"), "Documents", "WhaleTalk", "config.json"),
    ]


def _dir_has_entries(path: str) -> bool:
    try:
        with os.scandir(path) as it:
            return any(True for _ in it)
    except OSError:
        return False


def resolve_data_dir(base_dir: str | None = None) -> str:
    """数据目录解析：env →（安装版 LOCALAPPDATA / 便携版 <base>/data）→ 可写校验 → ~/Documents/WhaleTalk。"""
    base = os.path.abspath(base_dir or _DEFAULT_BASE)
    env_dir = os.environ.get("WHALETALK_DATA_DIR", "").strip()
    if env_dir:
        try:
            os.makedirs(env_dir, exist_ok=True)
            return os.path.abspath(env_dir)
        except Exception:  # silent-except: env 目录不可写时回退默认目录
            pass
    if is_installed(base):
        preferred = os.path.join(installed_root(), "data")
    else:
        preferred = os.path.join(base, "data")
    if _writable_dir(preferred):
        return preferred
    return os.path.join(os.path.expanduser("~"), "Documents", "WhaleTalk")


def resolve_config_path(base_dir: str | None = None) -> str:
    """配置路径解析：env → 安装版 %LOCALAPPDATA%\\WhaleTalk\\config.json / 便携版 <base>/config.json。"""
    base = os.path.abspath(base_dir or _DEFAULT_BASE)
    env_cfg = os.environ.get("WHALETALK_CONFIG", "").strip()
    if env_cfg:
        return os.path.abspath(env_cfg)
    if is_installed(base):
        return os.path.join(installed_root(), "config.json")
    return os.path.join(base, "config.json")


# ── 安装版旧数据迁移（一次性、只复制不删除）────────────────────────────────

_LAST_MIGRATION: dict | None = None


def last_migration() -> dict | None:
    """最近一次 configure_runtime 触发的迁移结果（无则 None）。"""
    return _LAST_MIGRATION


def migrate_legacy_data(base_dir: str | None = None) -> dict:
    """安装版首次启动：把旧位置的数据/配置**复制**到 %LOCALAPPDATA%\\WhaleTalk（不删旧数据）。

    只在安装版（`<base>/.installed` 存在）且尚未执行过迁移（`.migration_done` 不存在）时生效；
    便携版/源码运行（无 `.installed`）直接返回空结果，不触碰任何目录。

    规则：
    - 配置：目标 `config.json` 不存在时，从 `<base>/config.json` → `~/Documents/WhaleTalk/config.json`
      取第一个存在的文件复制；目标已存在则保持目标不动。
    - 数据：目标数据目录为空时，从 `<base>/data` → `~/Documents/WhaleTalk` 取第一个非空目录整体复制；
      目标已有内容则绝不覆盖。
    - 无论是否有内容可迁，都写入 `.migration_done` 哨兵：迁移只尝试一次。
    - WHALETALK_DATA_DIR / WHALETALK_CONFIG 显式指定时，以指定路径作为目标（仍只在安装版生效）。

    返回 {"migrated": bool, "data_from": str|None, "config_from": str|None,
          "target_data": str, "target_config": str, "error": str|None}。
    """
    base = os.path.abspath(base_dir or _DEFAULT_BASE)
    root = installed_root()
    env_data = os.environ.get("WHALETALK_DATA_DIR", "").strip()
    env_cfg = os.environ.get("WHALETALK_CONFIG", "").strip()
    result = {
        "migrated": False,
        "data_from": None,
        "config_from": None,
        "target_data": os.path.abspath(env_data) if env_data else os.path.join(root, "data"),
        "target_config": os.path.abspath(env_cfg) if env_cfg else os.path.join(root, "config.json"),
        "error": None,
    }
    if not is_installed(base):
        return result
    sentinel = os.path.join(root, MIGRATION_SENTINEL)
    if os.path.exists(sentinel):
        return result
    try:
        os.makedirs(root, exist_ok=True)
        target_data = result["target_data"]
        target_cfg = result["target_config"]
        # 1) 配置：目标缺失才复制旧配置（旧 config.json 里的 DPAPI 密文同机同用户可解密）
        if not os.path.exists(target_cfg):
            for src_cfg in _legacy_config_paths(base):
                if os.path.abspath(src_cfg) == os.path.abspath(target_cfg):
                    continue
                if os.path.isfile(src_cfg):
                    os.makedirs(os.path.dirname(target_cfg) or ".", exist_ok=True)
                    shutil.copy2(src_cfg, target_cfg)
                    result["config_from"] = os.path.abspath(src_cfg)
                    break
        # 2) 数据：目标为空才整体复制第一个非空旧目录
        if not _dir_has_entries(target_data):
            for src_dir in _legacy_data_dirs(base):
                src_abs = os.path.abspath(src_dir)
                if src_abs == os.path.abspath(target_data) or not _dir_has_entries(src_abs):
                    continue
                os.makedirs(target_data, exist_ok=True)
                shutil.copytree(src_abs, target_data, dirs_exist_ok=True)
                result["data_from"] = src_abs
                break
        result["migrated"] = bool(result["data_from"] or result["config_from"])
        try:
            with open(sentinel, "w", encoding="utf-8") as f:
                json.dump({**result, "at": time.strftime("%Y-%m-%d %H:%M:%S")}, f, ensure_ascii=False)
        except OSError:  # silent-except: 哨兵写失败不影响本次迁移结果，下次最多重试（目标非空不会覆盖）
            pass
        if result["migrated"]:
            logger.info(
                "安装版首次启动：已迁移旧数据（data_from=%s, config_from=%s）→ %s",
                result["data_from"], result["config_from"], root,
            )
    except Exception as e:  # noqa: BLE001 - 迁移失败不阻断启动（旧数据保持原样）
        result["error"] = str(e)
        logger.warning("旧数据迁移失败（旧数据保持原样，继续使用新目录启动）：%s", e, exc_info=True)
    return result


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
    """显式配置并返回 Runtime（启动时调用一次；测试可用于隔离数据目录）。

    传入既有 Runtime 或显式 data_dir/config_path 时不触发安装版旧数据迁移
    （调用方自行掌管路径）；否则先尝试一次性迁移再解析路径。
    """
    global _RUNTIME, _LAST_MIGRATION
    if runtime is None:
        if data_dir is None and config_path is None:
            try:
                _LAST_MIGRATION = migrate_legacy_data(base_dir)
            except Exception:  # silent-except: 迁移异常绝不能阻断 Runtime 创建
                _LAST_MIGRATION = None
        rt = Runtime.create(base_dir=base_dir, data_dir=data_dir, config_path=config_path)
    else:
        rt = runtime
    with _RUNTIME_LOCK:
        _RUNTIME = rt
    return rt


def get_runtime() -> Runtime:
    if _RUNTIME is None:
        return configure_runtime()
    return _RUNTIME


def reset_runtime() -> None:
    """仅测试/嵌入场景使用：清空已配置 Runtime。"""
    global _RUNTIME, _LAST_MIGRATION
    with _RUNTIME_LOCK:
        _RUNTIME = None
        _LAST_MIGRATION = None
