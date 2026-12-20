#!/usr/bin/env python3
"""版本与发布纪律门禁（P0）。

背景：VERSION 已是单一事实源，但历史上出现过「源码 3.28.0、CHANGELOG 顶部仍是
未发版、git 没有对应 tag」的三方漂移，也曾一次积压 7 条「未发版」才发版。
本门禁分两档：

    --check   CI 用：VERSION 合法；CHANGELOG 顶部要么是「未发版」，要么就是
              当前 VERSION；未发版纪律（每条带日期、最多 2 条、最老一条不超过
              21 天）；README / MODULES / AI 指南 / SECURITY 的版本引用与
              VERSION 一致。未打 tag 只警告。
    --strict  发版用：在 --check 基础上要求 CHANGELOG 顶部就是当前 VERSION 的
              版本标题、全文不再残留「未发版」，且 git tag v<VERSION> 存在并
              位于 HEAD 的历史中。

用法：
    python tools/check_release.py --check
    python tools/check_release.py --strict
    python tools/check_release.py --check --today 2026-12-16   # 测试/回溯用
"""

from __future__ import annotations

import argparse
import datetime as _dt
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
VERSION_FILE = REPO / "config_defaults.py"
CHANGELOG = REPO / "CHANGELOG.md"
README = REPO / "README.md"
MODULES = REPO / "MODULES.md"
AI_GUIDE = REPO / "docs" / "AI_PROJECT_GUIDE.md"
SECURITY = REPO / "SECURITY.md"

# 未发版纪律阈值：超过任一阈值即视为「攒太久没发版」，CI 直接失败。
MAX_UNRELEASED_SECTIONS = 2
MAX_UNRELEASED_AGE_DAYS = 21

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # silent-except: 控制台不支持 reconfigure 时保持默认编码
        pass

SEMVER = re.compile(r"^\d+\.\d+\.\d+$")
HEADING_VERSION = re.compile(r"^##\s+(?:\[)?v?(\d+\.\d+\.\d+)(?:\])?")
HEADING_UNRELEASED = re.compile(r"^##\s*未发版")
UNRELEASED_DATED = re.compile(r"^##\s*未发版（(\d{4}-\d{2}-\d{2})）")
# 未发版小节内的子标题不得出现 vX.Y(.Z) 版本号：未发布改动不是版本，不得伪装成已发版
SUBHEADING_RE = re.compile(r"^#{3,6}\s")
SUBHEADING_VERSION_RE = re.compile(r"(?<![0-9A-Za-z.])v\d+\.\d+(?:\.\d+)?(?![0-9A-Za-z])")


def read_version() -> str:
    text = VERSION_FILE.read_text(encoding="utf-8", errors="replace")
    m = re.search(r'^VERSION\s*=\s*"([^"]+)"', text, re.M)
    if not m:
        raise SystemExit("[发布门禁] config_defaults.py 找不到 VERSION")
    version = m.group(1).strip()
    if not SEMVER.match(version):
        raise SystemExit(f"[发布门禁] VERSION 不是 x.y.z：{version!r}")
    return version


def first_changelog_section(text: str) -> tuple[str, str]:
    """返回 (类型, 版本)：类型为 unreleased / version / unknown。"""
    for line in text.splitlines():
        if not line.startswith("## "):
            continue
        if HEADING_UNRELEASED.match(line):
            return "unreleased", ""
        m = HEADING_VERSION.match(line)
        if m:
            return "version", m.group(1)
        return "unknown", line.strip()
    return "unknown", ""


def changelog_versions(text: str) -> list[str]:
    out = []
    for line in text.splitlines():
        if line.startswith("## "):
            m = HEADING_VERSION.match(line)
            if m:
                out.append(m.group(1))
    return out


def unreleased_sections(text: str) -> list[tuple[int, str, str | None]]:
    """列出所有「未发版」小节：(行号, 标题原文, 日期字符串或 None)。"""
    out: list[tuple[int, str, str | None]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if not HEADING_UNRELEASED.match(line):
            continue
        m = UNRELEASED_DATED.match(line)
        out.append((lineno, line.strip(), m.group(1) if m else None))
    return out


def unreleased_heading_version_errors(text: str) -> list[str]:
    """「未发版」小节内的子标题不得带 vX.Y(.Z) 版本号。

    历史问题：未发版小节里写着「### 第 4 轮 B 起步（v3.36）」……（v3.30），
    实际 VERSION 仍是 3.29.0，文档读者会把未发布内容误当成已发布版本。
    """
    errors: list[str] = []
    in_unreleased = False
    for lineno, line in enumerate(text.splitlines(), start=1):
        if line.startswith("## "):
            in_unreleased = bool(HEADING_UNRELEASED.match(line))
            continue
        if not in_unreleased or not SUBHEADING_RE.match(line):
            continue
        m = SUBHEADING_VERSION_RE.search(line)
        if m:
            errors.append(
                f"CHANGELOG 第 {lineno} 行：未发版小节的子标题出现版本号 {m.group(0)}"
                f"（未发布内容不得标成版本号，请改写为「第 N 轮/代号」）：{line.strip()[:60]}"
            )
    return errors


def unreleased_discipline_errors(text: str, today: _dt.date) -> list[str]:
    """未发版纪律：带日期、数量上限、积压时长上限、子标题不得带版本号。"""
    errors: list[str] = unreleased_heading_version_errors(text)
    sections = unreleased_sections(text)
    if not sections:
        return errors
    if len(sections) > MAX_UNRELEASED_SECTIONS:
        errors.append(
            f"CHANGELOG 积压 {len(sections)} 条「未发版」（上限 {MAX_UNRELEASED_SECTIONS} 条）"
            f"——请归并成正式版本并打 tag"
        )
    for lineno, heading, date_str in sections:
        if not date_str:
            errors.append(
                f"CHANGELOG 第 {lineno} 行「未发版」缺少日期（应为 "
                f"## 未发版（YYYY-MM-DD）—— 标题）：{heading[:60]}"
            )
            continue
        try:
            day = _dt.date.fromisoformat(date_str)
        except ValueError:
            errors.append(f"CHANGELOG 第 {lineno} 行「未发版」日期非法：{date_str}")
            continue
        age = (today - day).days
        if age < -1:
            errors.append(
                f"CHANGELOG 第 {lineno} 行「未发版」日期 {date_str} 晚于今天 {today.isoformat()}"
            )
        elif age > MAX_UNRELEASED_AGE_DAYS:
            errors.append(
                f"CHANGELOG 第 {lineno} 行「未发版」({date_str}) 已积压 {age} 天"
                f"（上限 {MAX_UNRELEASED_AGE_DAYS} 天）——请发版收口"
            )
    return errors


def git_tag_exists(version: str) -> bool:
    try:
        out = subprocess.check_output(
            ["git", "tag", "--list", f"v{version}"],
            cwd=str(REPO), text=True, stderr=subprocess.DEVNULL,
        )
        return bool(out.strip())
    except Exception:  # silent-except: 非 git 目录/无 git 命令时视为无 tag
        return False


def git_tag_on_head_history(version: str) -> bool:
    """tag v<version> 存在且是 HEAD 的祖先（或就是 HEAD）。"""
    try:
        r = subprocess.run(
            ["git", "merge-base", "--is-ancestor", f"v{version}", "HEAD"],
            cwd=str(REPO), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        return r.returncode == 0
    except Exception:  # silent-except: 非 git 目录/无 git 命令时视为不满足
        return False


def _doc_version_findings(
    path: Path,
    label: str,
    patterns: list[tuple[str, str]],
    version: str,
) -> list[str]:
    """按 (说明, 正则) 逐条核对文档里的版本引用；缺文件/缺引用/不一致都报错。"""
    errors: list[str] = []
    if not path.exists():
        return [f"缺少文档：{label}（{path}）"]
    text = path.read_text(encoding="utf-8", errors="replace")
    for desc, pattern in patterns:
        m = re.search(pattern, text, re.M)
        if not m:
            errors.append(
                f"{label} 中找不到版本引用「{desc}」（文档格式变了？请同步更新 tools/check_release.py）"
            )
            continue
        if m.group(1) != version:
            errors.append(f"{label}「{desc}」为 {m.group(1)}，VERSION 为 {version}")
    return errors


def doc_version_checks(version: str) -> list[str]:
    major_minor = ".".join(version.split(".")[:2])
    errors: list[str] = []
    errors.extend(_doc_version_findings(
        README, "README.md",
        [
            ("当前 **x.y.z**", r"当前\s*\*\*([0-9]+\.[0-9]+\.[0-9]+)\*\*"),
            ("WhaleTalk vx.y.z", r"WhaleTalk\s+v([0-9]+\.[0-9]+\.[0-9]+)"),
        ],
        version,
    ))
    errors.extend(_doc_version_findings(
        MODULES, "MODULES.md",
        [("模块地图（vx.y.z", r"模块地图（v([0-9]+\.[0-9]+\.[0-9]+)")],
        version,
    ))
    errors.extend(_doc_version_findings(
        AI_GUIDE, "docs/AI_PROJECT_GUIDE.md",
        [
            ("速查手册（vx.y.z", r"速查手册（v([0-9]+\.[0-9]+\.[0-9]+)"),
            ("VERSION（当前 `x.y.z`）", r"`VERSION`（当前 `([0-9]+\.[0-9]+\.[0-9]+)`）"),
        ],
        version,
    ))
    errors.extend(_doc_version_findings(
        SECURITY, "SECURITY.md",
        [("支持版本 x.y.x（main 分支）", r"^\|\s*([0-9]+\.[0-9]+)\.x（main 分支）")],
        major_minor,
    ))
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="版本/CHANGELOG/tag 一致性门禁")
    parser.add_argument("--check", action="store_true", help="CI 档：宽松，未打 tag 只警告")
    parser.add_argument("--strict", action="store_true", help="发版档：必须有 tag 与版本标题")
    parser.add_argument("--today", help="覆盖今天日期 YYYY-MM-DD（测试/回溯用）")
    args = parser.parse_args(argv)
    strict = bool(args.strict)
    try:
        today = _dt.date.fromisoformat(args.today) if args.today else _dt.date.today()
    except ValueError:
        print(f"[发布门禁] --today 非法：{args.today!r}")
        return 1

    version = read_version()
    text = CHANGELOG.read_text(encoding="utf-8", errors="replace")
    kind, top_version = first_changelog_section(text)
    errors: list[str] = []
    warnings: list[str] = []

    if not text.lstrip().startswith("#"):
        errors.append("CHANGELOG.md 为空或缺少标题")

    if kind == "unreleased":
        if strict:
            errors.append(f"发版模式不允许 CHANGELOG 顶部仍是「未发版」（VERSION={version}）")
        else:
            warnings.append("CHANGELOG 顶部是「未发版」：发版时请改成版本标题并打 tag")
    elif kind == "version":
        if top_version != version:
            errors.append(
                f"CHANGELOG 顶部版本 {top_version} 与 VERSION {version} 不一致"
            )
    else:
        errors.append(f"CHANGELOG 第一个二级标题无法识别：{top_version!r}")

    sections = unreleased_sections(text)
    if strict:
        if sections:
            errors.append(
                f"发版模式不允许残留「未发版」条目（还有 {len(sections)} 条），请归并进当前版本"
            )
        if version not in changelog_versions(text):
            errors.append(f"CHANGELOG 中没有 {version} 的版本条目")
    else:
        errors.extend(unreleased_discipline_errors(text, today))
        if version not in changelog_versions(text) and kind != "unreleased":
            errors.append(f"CHANGELOG 中没有 {version} 的版本条目")

    errors.extend(doc_version_checks(version))

    has_tag = git_tag_exists(version)
    if strict:
        if not has_tag:
            errors.append(f"缺少 git tag v{version}（发版必须打 tag）")
        elif not git_tag_on_head_history(version):
            errors.append(f"git tag v{version} 不在 HEAD 的历史中（tag 打错分支或仓库？）")
    elif not has_tag:
        warnings.append(f"当前 VERSION 尚无 git tag v{version}（发版时补上）")

    for w in warnings:
        print(f"[发布门禁] 警告：{w}")
    if errors:
        print("[发布门禁] 失败：")
        for e in errors:
            print(f"  - {e}")
        return 1
    unreleased_note = f"，未发版={len(sections)}" if sections else ""
    print(
        f"[发布门禁] 通过：VERSION={version}，CHANGELOG 顶部={kind}"
        f"{('/' + top_version) if top_version else ''}，tag={'有' if has_tag else '无'}"
        f"{unreleased_note}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
