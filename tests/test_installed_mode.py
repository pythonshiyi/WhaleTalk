"""安装版布局回归（P1-2）：数据/配置落在 %LOCALAPPDATA%\\WhaleTalk，旧数据一次性复制迁移。

约定：
- 程序目录有 `.installed` 标记（Inno Setup 安装包写入）= 安装版：数据/配置进 LOCALAPPDATA；
- 无标记 = 便携版/源码运行：保持 `<程序目录>/data` 与 `<程序目录>/config.json`（行为不变）；
- 首次安装版启动把旧 `<base>/data`、`<base>/config.json`、`~/Documents/WhaleTalk` 复制到新位置，
  **只复制不删除**、目标已有内容不覆盖、只尝试一次（`.migration_done` 哨兵）。
"""
import os
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import runtime  # noqa: E402


@pytest.fixture
def env(tmp_path, monkeypatch):
    base = tmp_path / "app"
    base.mkdir()
    local = tmp_path / "localappdata"
    home = tmp_path / "home"
    local.mkdir()
    home.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv("WHALETALK_DATA_DIR", raising=False)
    monkeypatch.delenv("WHALETALK_CONFIG", raising=False)
    # 让单例全局在用例结束后自动恢复
    monkeypatch.setattr(runtime, "_RUNTIME", runtime._RUNTIME)
    monkeypatch.setattr(runtime, "_LAST_MIGRATION", runtime._LAST_MIGRATION)
    return {"base": base, "local": local, "home": home, "root": local / "WhaleTalk"}


def _mark_installed(base: Path):
    (base / ".installed").write_text("installed=1\n", encoding="utf-8")


def test_non_installed_keeps_portable_layout(env):
    base = env["base"]
    assert runtime.is_installed(str(base)) is False
    assert runtime.resolve_data_dir(str(base)) == str(base / "data")
    assert runtime.resolve_config_path(str(base)) == str(base / "config.json")


def test_installed_uses_localappdata(env):
    base = env["base"]
    _mark_installed(base)
    assert runtime.is_installed(str(base)) is True
    assert runtime.resolve_data_dir(str(base)) == str(env["root"] / "data")
    assert runtime.resolve_config_path(str(base)) == str(env["root"] / "config.json")


def test_env_overrides_win_in_installed_mode(env, monkeypatch):
    base = env["base"]
    _mark_installed(base)
    custom_data = str(env["base"].parent / "custom-data")
    custom_cfg = str(env["base"].parent / "custom.json")
    monkeypatch.setenv("WHALETALK_DATA_DIR", custom_data)
    monkeypatch.setenv("WHALETALK_CONFIG", custom_cfg)
    assert runtime.resolve_data_dir(str(base)) == custom_data
    assert runtime.resolve_config_path(str(base)) == custom_cfg


def test_non_installed_never_migrates(env):
    base = env["base"]
    (base / "data" / "history").mkdir(parents=True)
    (base / "data" / "stats.json").write_text("{}", encoding="utf-8")
    (base / "config.json").write_text("{}", encoding="utf-8")
    res = runtime.migrate_legacy_data(str(base))
    assert res["migrated"] is False
    assert not (env["root"] / "data").exists()
    assert not (env["root"] / "config.json").exists()


def test_installed_migrates_old_data_and_config_once(env):
    base = env["base"]
    _mark_installed(base)
    old_data = base / "data"
    (old_data / "history").mkdir(parents=True)
    (old_data / "stats.json").write_text('{"x":1}', encoding="utf-8")
    (old_data / "history" / "s1.json").write_text("{}", encoding="utf-8")
    old_cfg = base / "config.json"
    old_cfg.write_text('{"api_key":""}', encoding="utf-8")

    res = runtime.migrate_legacy_data(str(base))
    assert res["migrated"] is True
    assert res["data_from"] == str(old_data)
    assert res["config_from"] == str(old_cfg)
    target = env["root"] / "data"
    assert (target / "stats.json").read_text(encoding="utf-8") == '{"x":1}'
    assert (target / "history" / "s1.json").is_file()
    assert (env["root"] / "config.json").read_text(encoding="utf-8") == '{"api_key":""}'
    # 只复制不删除：旧数据保持原样
    assert (old_data / "stats.json").is_file() and old_cfg.is_file()
    # 哨兵写入安装版根目录
    assert (env["root"] / runtime.MIGRATION_SENTINEL).is_file()

    # 只尝试一次：即使用户删了/改了新目录内容，也不会再次从旧目录覆盖/复活
    (target / "stats.json").write_text('{"x":2}', encoding="utf-8")
    res2 = runtime.migrate_legacy_data(str(base))
    assert res2["migrated"] is False
    assert (target / "stats.json").read_text(encoding="utf-8") == '{"x":2}'


def test_installed_migration_does_not_overwrite_existing_target(env):
    base = env["base"]
    _mark_installed(base)
    (base / "data").mkdir()
    (base / "data" / "old.txt").write_text("old", encoding="utf-8")
    (base / "config.json").write_text('{"old":1}', encoding="utf-8")
    target = env["root"] / "data"
    target.mkdir(parents=True)
    (target / "keep.txt").write_text("keep", encoding="utf-8")
    (env["root"] / "config.json").write_text('{"new":1}', encoding="utf-8")

    res = runtime.migrate_legacy_data(str(base))
    assert res["migrated"] is False
    assert res["data_from"] is None and res["config_from"] is None
    assert (target / "keep.txt").read_text(encoding="utf-8") == "keep"
    assert not (target / "old.txt").exists()
    assert (env["root"] / "config.json").read_text(encoding="utf-8") == '{"new":1}'


def test_installed_falls_back_to_documents_legacy(env):
    base = env["base"]
    _mark_installed(base)
    # 旧版 Documents\WhaleTalk 本身就是数据目录（数据文件直接位于其中，旁边是 config.json）
    docs = env["home"] / "Documents" / "WhaleTalk"
    docs.mkdir(parents=True)
    (docs / "memory.json").write_text('{"m":1}', encoding="utf-8")
    (docs / "config.json").write_text('{"api_key":""}', encoding="utf-8")

    res = runtime.migrate_legacy_data(str(base))
    assert res["migrated"] is True
    assert res["data_from"] == str(docs)
    assert res["config_from"] == str(docs / "config.json")
    assert (env["root"] / "data" / "memory.json").read_text(encoding="utf-8") == '{"m":1}'
    assert (env["root"] / "config.json").is_file()


def test_configure_runtime_installed_triggers_migration(env):
    base = env["base"]
    _mark_installed(base)
    (base / "data").mkdir()
    (base / "data" / "stats.json").write_text('{"n":3}', encoding="utf-8")

    rt = runtime.configure_runtime(base_dir=str(base))
    assert rt.data_dir == str(env["root"] / "data")
    assert rt.config_path == str(env["root"] / "config.json")
    mig = runtime.last_migration()
    assert mig and mig["migrated"] is True
    assert (env["root"] / "data" / "stats.json").read_text(encoding="utf-8") == '{"n":3}'


def test_configure_runtime_with_explicit_data_dir_skips_migration(env):
    base = env["base"]
    _mark_installed(base)
    (base / "data").mkdir()
    (base / "data" / "stats.json").write_text("{}", encoding="utf-8")
    custom = str(env["base"].parent / "explicit")
    rt = runtime.configure_runtime(base_dir=str(base), data_dir=custom)
    assert rt.data_dir == custom
    assert not (env["root"] / "data").exists()


def test_web_crawl_data_dir_follows_runtime(env, monkeypatch):
    """web_crawl 默认数据目录随运行时数据目录走（安装版不再写进只读程序目录）。"""
    import web_crawl.config as wcfg
    monkeypatch.delenv("WHALETALK_WEB_CRAWL_DIR", raising=False)
    rt = runtime.configure_runtime(base_dir=str(env["base"]))
    assert wcfg.data_dir() == os.path.join(rt.data_dir, "web_crawl")
