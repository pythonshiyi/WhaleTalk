"""P0 新用户零环境启动：静态契约测试（不实际下载/启动，只锁住关键入口与工作流）。

背景：此前全新 Windows 机器（无 Python / 无 Node）从仓库下载后没有可走的路——
bootstrap.py 本身就需要 Python。P0 补齐：
  1) 根目录「启动鲸语.cmd」双击入口（纯 ASCII 转发，中文提示都在 PowerShell 里）；
  2) tools/bootstrap_windows.ps1：找 .venv/随包 Python/系统 Python，都没有则下载 uv +
     独立 Python 3.12 建 .venv；检测到便携离线包时自动 --offline --wheel-dir；
  3) .github/workflows/release.yml：tag 时自动产出「预构建 dist + 离线 wheels + 随包
     Python 3.12」的便携 zip 并挂到 Release。
本文件把这些契约固化，防止后续重构悄悄删掉其中任一环。
"""
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CMD = REPO / "启动鲸语.cmd"
PS1 = REPO / "tools" / "bootstrap_windows.ps1"
RELEASE = REPO / ".github" / "workflows" / "release.yml"


def test_root_launcher_exists_and_is_ascii_forwarder():
    assert CMD.is_file(), "仓库根目录缺少「启动鲸语.cmd」双击入口"
    raw = CMD.read_bytes()
    assert raw.decode("ascii")  # 纯 ASCII：避免 cmd 代码页导致中文注释被错误切行
    text = raw.decode("ascii")
    assert "bootstrap_windows.ps1" in text
    assert "-ExecutionPolicy Bypass" in text
    assert "%~dp0" in text


def test_windows_launcher_prepares_python_without_prerequisites():
    assert PS1.is_file()
    raw = PS1.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf"), "PowerShell 5.1 需要 UTF-8 BOM 才能正确解析中文"
    text = raw.decode("utf-8-sig")
    for frag in (
        "portable\\python\\python.exe",     # 便携版随包 Python 优先（断网可用）
        "WHALETALK_LAUNCHER_SKIP_SYSTEM_PYTHON",
        "uv venv",                          # 无 Python 时用 uv 下载独立 Python 建 venv
        "registry.npmmirror.com",           # uv 下载 Python 的国内镜像回退
        "bootstrap.py",
        "--offline",
        "--wheel-dir",
    ):
        assert frag in text, f"bootstrap_windows.ps1 缺少关键逻辑：{frag}"


def test_release_workflow_builds_offline_portable_zip():
    assert RELEASE.is_file(), "缺少 release 工作流（此前只有 ci.yml，没有发布产物）"
    text = RELEASE.read_text(encoding="utf-8")
    for frag in (
        "tags:",                    # 打 tag 触发
        "npm ci",
        "npm run build",            # 预构建 webui/dist（用户无需 Node）
        "pip wheel",                # 离线 wheels（sdist 包也构建成 wheel）
        "uv python install",        # 随包独立 Python 3.12（用户无需预装 Python）
        "git archive",
        "7z",
        "portable\\python",
        "wheels",
        "softprops/action-gh-release",
    ):
        assert frag in text, f"release.yml 缺少关键步骤：{frag}"


# ── P1-1 Inno Setup 安装包契约 ────────────────────────────────────────
ISS = REPO / "installer" / "WhaleTalk.iss"
MARKER = REPO / "installer" / "installed.marker"
CHINESE_ISL = REPO / "installer" / "ChineseSimplified.isl"


def test_installer_script_contract():
    assert ISS.is_file(), "缺少 installer/WhaleTalk.iss"
    raw = ISS.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf"), "Inno Setup 中文脚本需要 UTF-8 BOM"
    text = raw.decode("utf-8-sig")
    for frag in (
        "PrivilegesRequired=lowest",                         # per-user，不弹 UAC
        r"DefaultDirName={localappdata}\Programs\WhaleTalk",
        "OutputBaseFilename=WhaleTalk-Setup-",
        'DestName: ".installed"',                            # 写入安装版标记 → 数据/配置分离
        "installed.marker",
        r"portable\python\python.exe",                       # 安装期用随包 Python 建 .venv
        "-m venv",
        r"_setup\uv.exe",                                    # 离线装依赖（uv 优先）
        "--no-index --find-links",
        "ChineseSimplified.isl",                             # 简体中文安装界面
        "鲸语 WhaleTalk",
        "--no-shortcuts",                                    # 避免 web_app 再建一套重复快捷方式
        "[UninstallDelete]",
        r'Name: "{app}"',                                    # 卸载清空整个程序目录（含运行时 pycache）
    ):
        assert frag in text, f"WhaleTalk.iss 缺少关键配置：{frag}"


def test_installer_assets_present():
    assert MARKER.is_file() and "installed=1" in MARKER.read_text(encoding="utf-8")
    assert CHINESE_ISL.is_file(), "缺中文语言文件（随仓库分发，CI 不依赖外网下载）"
    assert CHINESE_ISL.read_bytes().startswith(b"\xef\xbb\xbf")


def test_release_workflow_builds_windows_installer():
    text = RELEASE.read_text(encoding="utf-8")
    for frag in (
        "ISCC.exe",
        r"installer\WhaleTalk.iss",
        "WhaleTalk-Setup-",
        "Build Windows installer (Inno Setup)",
        "uv.exe",
    ):
        assert frag in text, f"release.yml 缺少安装包构建步骤：{frag}"
