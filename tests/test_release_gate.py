"""发布纪律门禁（tools/check_release.py）的回归测试。

覆盖：文档版本引用一致性、未发版日期/数量/积压时长、strict 模式
（禁止未发版残留、必须打 tag 且 tag 位于 HEAD 历史中）。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
for p in (str(REPO), str(REPO / "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

import check_release  # noqa: E402

_REAL_TAG_EXISTS = check_release.git_tag_exists
_REAL_TAG_ANCESTOR = check_release.git_tag_on_head_history

TODAY = "2026-12-16"

GOOD_CHANGELOG = (
    "# 更新记录 / Changelog\n"
    "\n"
    "## v3.29.0（2026-12-16）—— 示例版本\n"
    "\n"
    "- 内容\n"
)
GOOD_README = (
    "当前 **3.29.0**\n"
    "\n"
    "**WhaleTalk v3.29.0** 示例\n"
)
GOOD_MODULES = "# 模块地图（v3.29.0 Web 版）\n"
GOOD_AI_GUIDE = (
    "# 鲸语 WhaleTalk 项目全览 · AI 开发速查手册（v3.29.0）\n"
    "\n"
    "- **版本单一源**：`config_defaults.py` 的 `VERSION`（当前 `3.29.0`）。\n"
)
GOOD_SECURITY = (
    "| 版本 | 支持状态 |\n"
    "|------|---------|\n"
    "| 3.29.x（main 分支） | ✅ 积极维护 |\n"
)


def _install(monkeypatch, tmp_path, **overrides):
    """在 tmp_path 造一套最小仓库文件并把 check_release 的路径全局指向它。"""
    files = {
        "config_defaults.py": 'VERSION = "3.29.0"\n',
        "CHANGELOG.md": GOOD_CHANGELOG,
        "README.md": GOOD_README,
        "MODULES.md": GOOD_MODULES,
        "docs/AI_PROJECT_GUIDE.md": GOOD_AI_GUIDE,
        "SECURITY.md": GOOD_SECURITY,
    }
    files.update(overrides)
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    monkeypatch.setattr(check_release, "REPO", tmp_path)
    monkeypatch.setattr(check_release, "VERSION_FILE", tmp_path / "config_defaults.py")
    monkeypatch.setattr(check_release, "CHANGELOG", tmp_path / "CHANGELOG.md")
    monkeypatch.setattr(check_release, "README", tmp_path / "README.md")
    monkeypatch.setattr(check_release, "MODULES", tmp_path / "MODULES.md")
    monkeypatch.setattr(check_release, "AI_GUIDE", tmp_path / "docs" / "AI_PROJECT_GUIDE.md")
    monkeypatch.setattr(check_release, "SECURITY", tmp_path / "SECURITY.md")
    # 默认不依赖外部 git 状态：tmp_path 可能位于真实仓库内，会误读外层 tag
    monkeypatch.setattr(check_release, "git_tag_exists", lambda v: False)
    monkeypatch.setattr(check_release, "git_tag_on_head_history", lambda v: False)
    return tmp_path


def _use_real_git(monkeypatch):
    monkeypatch.setattr(check_release, "git_tag_exists", _REAL_TAG_EXISTS)
    monkeypatch.setattr(check_release, "git_tag_on_head_history", _REAL_TAG_ANCESTOR)


def _run(argv):
    return check_release.main(argv)


def _git(cwd, *args):
    return subprocess.run(
        ["git", *args], cwd=str(cwd), check=True,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def _init_git(tmp_path, tag: str | None = "v3.29.0"):
    _git(tmp_path, "init")
    _git(tmp_path, "add", "-A")
    _git(
        tmp_path, "-c", "user.name=t", "-c", "user.email=t@example.com",
        "commit", "-m", "release",
    )
    if tag:
        _git(tmp_path, "tag", tag)


# ── 真实仓库 ────────────────────────────────────────────────────────────


def test_real_repo_check_passes():
    assert _run(["--check"]) == 0


# ── --check：正常与文档版本引用 ─────────────────────────────────────────


def test_good_fixture_passes(monkeypatch, tmp_path):
    _install(monkeypatch, tmp_path)
    assert _run(["--check", "--today", TODAY]) == 0


def test_readme_version_mismatch_fails(monkeypatch, tmp_path):
    _install(monkeypatch, tmp_path, **{"README.md": GOOD_README.replace("3.29.0", "3.28.0")})
    assert _run(["--check", "--today", TODAY]) == 1


def test_modules_version_mismatch_fails(monkeypatch, tmp_path):
    _install(monkeypatch, tmp_path, **{"MODULES.md": GOOD_MODULES.replace("3.29.0", "3.28.0")})
    assert _run(["--check", "--today", TODAY]) == 1


def test_ai_guide_version_mismatch_fails(monkeypatch, tmp_path):
    _install(monkeypatch, tmp_path, **{"docs/AI_PROJECT_GUIDE.md": GOOD_AI_GUIDE.replace("3.29.0", "3.28.0")})
    assert _run(["--check", "--today", TODAY]) == 1


def test_security_major_minor_mismatch_fails(monkeypatch, tmp_path):
    _install(monkeypatch, tmp_path, **{"SECURITY.md": GOOD_SECURITY.replace("3.29.x", "3.28.x")})
    assert _run(["--check", "--today", TODAY]) == 1


def test_missing_version_reference_fails(monkeypatch, tmp_path):
    _install(monkeypatch, tmp_path, **{"MODULES.md": "# 模块地图（没有版本号）\n"})
    assert _run(["--check", "--today", TODAY]) == 1


def test_top_version_mismatch_fails(monkeypatch, tmp_path):
    _install(
        monkeypatch, tmp_path,
        **{"CHANGELOG.md": GOOD_CHANGELOG.replace("v3.29.0", "v3.30.0")},
    )
    assert _run(["--check", "--today", TODAY]) == 1


# ── --check：未发版纪律 ─────────────────────────────────────────────────


def _with_unreleased(*sections: str) -> str:
    """在已发版 v3.29.0 之上插入若干条未发版小节（模拟下一轮开发）。"""
    top = "".join(f"## {s}\n\n- 内容\n\n" for s in sections)
    return "# 更新记录 / Changelog\n\n" + top + GOOD_CHANGELOG.split("\n\n", 1)[1]


def test_one_dated_unreleased_passes(monkeypatch, tmp_path):
    _install(
        monkeypatch, tmp_path,
        **{"CHANGELOG.md": _with_unreleased("未发版（2026-12-15）—— 🎯 新功能")},
    )
    assert _run(["--check", "--today", TODAY]) == 0


def test_too_many_unreleased_sections_fails(monkeypatch, tmp_path):
    _install(
        monkeypatch, tmp_path,
        **{"CHANGELOG.md": _with_unreleased(
            "未发版（2026-12-15）—— 一",
            "未发版（2026-12-14）—— 二",
            "未发版（2026-12-13）—— 三",
        )},
    )
    assert _run(["--check", "--today", TODAY]) == 1


def test_stale_unreleased_fails(monkeypatch, tmp_path):
    _install(
        monkeypatch, tmp_path,
        **{"CHANGELOG.md": _with_unreleased("未发版（2026-11-01）—— 老改动")},
    )
    assert _run(["--check", "--today", TODAY]) == 1


def test_unreleased_at_age_limit_passes(monkeypatch, tmp_path):
    # 2026-11-25 到 2026-12-16 正好 21 天（上限本身允许）
    _install(
        monkeypatch, tmp_path,
        **{"CHANGELOG.md": _with_unreleased("未发版（2026-11-25）—— 压线")},
    )
    assert _run(["--check", "--today", TODAY]) == 0


def test_unreleased_without_date_fails(monkeypatch, tmp_path):
    _install(
        monkeypatch, tmp_path,
        **{"CHANGELOG.md": _with_unreleased("未发版—— 没日期")},
    )
    assert _run(["--check", "--today", TODAY]) == 1


def test_unreleased_subheading_with_version_label_fails(monkeypatch, tmp_path):
    """未发版小节的子标题写 v3.36 之类版本号 → 必须报错（防未发布内容冒充版本）。"""
    bad = _with_unreleased("未发版（2026-12-15）—— 新功能").replace(
        "- 内容\n", "### 第 4 轮 B 起步（v3.36）\n\n- 内容\n", 1,
    )
    _install(monkeypatch, tmp_path, **{"CHANGELOG.md": bad})
    assert _run(["--check", "--today", TODAY]) == 1


def test_unreleased_subheading_without_version_passes(monkeypatch, tmp_path):
    ok = _with_unreleased("未发版（2026-12-15）—— 新功能").replace(
        "- 内容\n", "### 第 4 轮 B 起步：显式 Runtime\n\n- 内容\n", 1,
    )
    _install(monkeypatch, tmp_path, **{"CHANGELOG.md": ok})
    assert _run(["--check", "--today", TODAY]) == 0


def test_future_unreleased_date_fails(monkeypatch, tmp_path):
    _install(
        monkeypatch, tmp_path,
        **{"CHANGELOG.md": _with_unreleased("未发版（2026-12-20）—— 未来")},
    )
    assert _run(["--check", "--today", TODAY]) == 1


# ── --strict：发版档 ─────────────────────────────────────────────────────


def test_strict_rejects_unreleased_top(monkeypatch, tmp_path):
    _install(
        monkeypatch, tmp_path,
        **{"CHANGELOG.md": _with_unreleased("未发版（2026-12-15）—— 🎯 新功能")},
    )
    assert _run(["--strict", "--today", TODAY]) == 1


def test_strict_requires_tag(monkeypatch, tmp_path):
    _install(monkeypatch, tmp_path)  # 非 git 目录 → 无 tag
    assert _run(["--strict", "--today", TODAY]) == 1


def test_strict_passes_with_tag_on_head(monkeypatch, tmp_path):
    _install(monkeypatch, tmp_path)
    _use_real_git(monkeypatch)
    try:
        _init_git(tmp_path, tag="v3.29.0")
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("本机无可用 git")
    assert _run(["--strict", "--today", TODAY]) == 0


def test_strict_rejects_tag_from_other_branch(monkeypatch, tmp_path):
    _install(monkeypatch, tmp_path)
    _use_real_git(monkeypatch)
    try:
        _init_git(tmp_path, tag=None)
        _git(tmp_path, "checkout", "-b", "side")
        _git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@example.com",
             "commit", "--allow-empty", "-m", "side")
        _git(tmp_path, "tag", "v3.29.0")
        _git(tmp_path, "checkout", "-")
        _git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@example.com",
             "commit", "--allow-empty", "-m", "main ahead")
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("本机无可用 git")
    assert _run(["--strict", "--today", TODAY]) == 1
