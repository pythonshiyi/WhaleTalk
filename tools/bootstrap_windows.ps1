#requires -Version 5.1
<#
鲸语 WhaleTalk · Windows 双击启动器（由仓库根目录「启动鲸语.cmd」调用）

目标：机器上什么编程环境都没有，也能双击一路跑起来：
  1) 已有可用 .venv → 直接复用（二次启动秒开，不重复安装）
  2) 便携版随包 Python（portable\python\python.exe）→ 免下载直接用
  3) 系统已装 Python 3.11+（py 启动器 / PATH / 常见目录）→ 用它建 .venv
  4) 都没有 → 自动下载单文件 uv（PyPI 优先，国内可走镜像；GitHub 兜底），
     再用 uv 下载独立 Python 3.12 并建好 .venv
随后统一交给 bootstrap.py（建 venv → 逐包装依赖 → 启动）。

便携版离线包（release workflow 产出）同时带 portable\python 与 wheels\*.whl，
检测到二者即自动以 --offline --wheel-dir 安装，全程无需联网（npm 也不需要：
webui\dist 已随包分发）。

测试/诊断用环境变量：
  WHALETALK_LAUNCHER_PREPARE_ONLY=1        只准备 Python 环境并打印解释器路径，不运行 bootstrap
  WHALETALK_LAUNCHER_SKIP_SYSTEM_PYTHON=1  跳过系统 Python 探测（模拟全新机器）
  WHALETALK_UV_URL                         指定 uv 发布 zip 下载地址
#>
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$Rest
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

$Root = Split-Path -Parent $PSScriptRoot
$VenvDir = Join-Path $Root '.venv'
$VenvPy = Join-Path $VenvDir 'Scripts\python.exe'
$BundledPy = Join-Path $Root 'portable\python\python.exe'
$WheelsDir = Join-Path $Root 'wheels'
$MinMajor = 3
$MinMinor = 11
$Preferred = '3.12'

function Write-Info([string]$msg) { Write-Host "[鲸语] $msg" }
function Write-Ok([string]$msg) { Write-Host "[鲸语] $msg" -ForegroundColor Green }
function Write-Bad([string]$msg) { Write-Host "[鲸语] $msg" -ForegroundColor Yellow }

function Test-Python([string]$exe, [string[]]$prefix = @()) {
    if (-not $exe) { return $false }
    if ($exe -match '[\\/]' -and -not (Test-Path -LiteralPath $exe)) { return $false }
    $code = "import sys; raise SystemExit(0 if sys.version_info >= ($MinMajor, $MinMinor) else 1)"
    try {
        $null = & $exe @prefix -c $code 2>$null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    }
}

function Find-SystemPython {
    $cands = @()
    foreach ($v in @('3.13', '3.12', '3.11', '3.14')) { $cands += , @('py', @("-$v")) }
    $cands += , @('py', @('-3'))
    $cands += , @('python', @())
    $cands += , @('python3', @())
    $patterns = @()
    if ($env:LOCALAPPDATA) { $patterns += (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python3*\python.exe') }
    $patterns += 'C:\Python3*\python.exe'
    if ($env:ProgramFiles) { $patterns += (Join-Path $env:ProgramFiles 'Python3*\python.exe') }
    foreach ($pat in $patterns) {
        $hits = @(Get-ChildItem -Path $pat -ErrorAction SilentlyContinue | Sort-Object FullName -Descending)
        foreach ($p in $hits) { $cands += , @($p.FullName, @()) }
    }
    foreach ($c in $cands) {
        if (Test-Python $c[0] $c[1]) { return @{ Exe = $c[0]; Prefix = $c[1] } }
    }
    return $null
}

function Get-UvExe {
    $known = @()
    if ($env:WHALETALK_UV) { $known += $env:WHALETALK_UV }
    $known += (Join-Path $Root 'portable\uv.exe')
    if ($env:LOCALAPPDATA) { $known += (Join-Path $env:LOCALAPPDATA 'WhaleTalk\bin\uv.exe') }
    foreach ($p in $known) {
        if ($p -and (Test-Path -LiteralPath $p)) { return $p }
    }
    $cmd = Get-Command uv.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return $null
}

function Save-File([string]$url, [string]$outFile, [int]$timeoutSec = 180) {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $outFile -TimeoutSec $timeoutSec
}

function Install-Uv {
    if (-not $env:LOCALAPPDATA) { return $null }
    $binDir = Join-Path $env:LOCALAPPDATA 'WhaleTalk\bin'
    New-Item -ItemType Directory -Force -Path $binDir | Out-Null
    $target = Join-Path $binDir 'uv.exe'
    $tmp = Join-Path ([IO.Path]::GetTempPath()) ('whaletalk-uv-' + [Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Force -Path $tmp | Out-Null
    $plat = if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64') { 'win_arm64' } else { 'win_amd64' }
    try {
        # 源 1：PyPI simple 索引上的 uv wheel（国内优先清华镜像；始终取最新版本，
        # wheel 即 zip，抽出 *.data/scripts/uv.exe 即为单文件可执行程序）
        $indexes = @('https://pypi.tuna.tsinghua.edu.cn/simple/uv/', 'https://pypi.org/simple/uv/')
        foreach ($index in $indexes) {
            try {
                $html = (Invoke-WebRequest -UseBasicParsing -Uri $index -TimeoutSec 25).Content
                $pat = 'href="([^"]*?uv-(\d+\.\d+\.\d+)-py3-none-' + $plat + '\.whl)[^"]*"'
                $bestVer = $null
                $bestHref = $null
                foreach ($m in [regex]::Matches($html, $pat)) {
                    $ver = [version]$m.Groups[2].Value
                    if (($null -eq $bestVer) -or ($ver -gt $bestVer)) {
                        $bestVer = $ver
                        $bestHref = $m.Groups[1].Value
                    }
                }
                if ($bestHref) {
                    $whlUrl = (New-Object System.Uri((New-Object System.Uri($index)), $bestHref)).AbsoluteUri
                    Write-Info ("正在下载 uv $bestVer 安装器（PyPI 源，约 15 MB）…")
                    $whl = Join-Path $tmp 'uv.whl'
                    Save-File $whlUrl $whl 180
                    Add-Type -AssemblyName System.IO.Compression.FileSystem
                    $zip = [IO.Compression.ZipFile]::OpenRead($whl)
                    try {
                        $entry = $zip.Entries | Where-Object { $_.FullName -like '*.data/scripts/uv.exe' } | Select-Object -First 1
                        if ($entry) {
                            [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $target, $true)
                            return $target
                        }
                    } finally {
                        $zip.Dispose()
                    }
                }
            } catch {
                Write-Bad ('PyPI 源获取 uv 失败：' + ($_.Exception.Message -split "`n")[0])
            }
        }

        # 源 2：显式覆盖 WHALETALK_UV_URL，或 GitHub Release（zip 内含 uv.exe）
        $arch = if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64') { 'aarch64' } else { 'x86_64' }
        $urls = @()
        if ($env:WHALETALK_UV_URL) { $urls += $env:WHALETALK_UV_URL }
        $urls += "https://github.com/astral-sh/uv/releases/latest/download/uv-$arch-pc-windows-msvc.zip"
        foreach ($u in $urls) {
            try {
                Write-Info '正在下载 uv（GitHub 源）…'
                $zipPath = Join-Path $tmp 'uv.zip'
                Save-File $u $zipPath 180
                $extract = Join-Path $tmp 'extract'
                Expand-Archive -LiteralPath $zipPath -DestinationPath $extract -Force
                $exe = Get-ChildItem -Path $extract -Recurse -Filter 'uv.exe' -ErrorAction SilentlyContinue | Select-Object -First 1
                if ($exe) {
                    Copy-Item -LiteralPath $exe.FullName -Destination $target -Force
                    return $target
                }
            } catch {
                Write-Bad ('GitHub 源获取 uv 失败：' + ($_.Exception.Message -split "`n")[0])
            }
        }
        return $null
    } finally {
        Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }
}

function New-VenvWithUv([string]$uv) {
    Write-Info "正在用 uv 准备独立 Python $Preferred 运行环境（约 60 MB，只需一次）…"
    $env:UV_LINK_MODE = 'copy'
    & $uv venv --no-project --seed --python $Preferred $VenvDir
    if ($LASTEXITCODE -ne 0) {
        # GitHub 下载不通时回退国内镜像（npmmirror 的 python-build-standalone 镜像）
        Write-Info '官方源下载 Python 失败，改走国内镜像重试…'
        $oldMirror = $env:UV_PYTHON_INSTALL_MIRROR
        $env:UV_PYTHON_INSTALL_MIRROR = 'https://registry.npmmirror.com/-/binary/python-build-standalone'
        try {
            & $uv venv --no-project --seed --python $Preferred $VenvDir
        } finally {
            if ($null -eq $oldMirror) { Remove-Item Env:\UV_PYTHON_INSTALL_MIRROR -ErrorAction SilentlyContinue }
            else { $env:UV_PYTHON_INSTALL_MIRROR = $oldMirror }
        }
    }
    if (-not (Test-Path -LiteralPath $VenvPy)) { return $false }
    return (Test-Python $VenvPy)
}

function Resolve-Python {
    # 1) 已有可用 .venv → 直接复用（二次启动秒开）
    if (Test-Path -LiteralPath $VenvPy) {
        if (Test-Python $VenvPy) {
            return @{ Exe = $VenvPy; Prefix = @(); Kind = 'venv' }
        }
        $bak = $VenvDir + '.broken-' + (Get-Date -Format 'yyyyMMddHHmmss')
        try {
            Move-Item -LiteralPath $VenvDir -Destination $bak -Force
            Write-Bad ('检测到损坏的 .venv，已改名备份为 ' + (Split-Path -Leaf $bak))
        } catch {
            Write-Bad '检测到损坏的 .venv，但改名备份失败，将继续尝试重建'
        }
    }
    # 2) 便携版随包 Python（断网可用）
    if ((Test-Path -LiteralPath $BundledPy) -and (Test-Python $BundledPy)) {
        return @{ Exe = $BundledPy; Prefix = @(); Kind = 'bundled' }
    }
    # 3) 系统 Python 3.11+
    if ($env:WHALETALK_LAUNCHER_SKIP_SYSTEM_PYTHON -ne '1') {
        $sys = Find-SystemPython
        if ($sys) { return @{ Exe = $sys.Exe; Prefix = $sys.Prefix; Kind = 'system' } }
    }
    # 4) uv 托管独立 Python
    Write-Info '未检测到可用的 Python 3.11+，正在自动准备（无需手动安装 Python）…'
    $uv = Get-UvExe
    if (-not $uv) { $uv = Install-Uv }
    if ($uv -and (New-VenvWithUv $uv)) {
        return @{ Exe = $VenvPy; Prefix = @(); Kind = 'uv' }
    }
    return $null
}

try {
    $info = Resolve-Python
} catch {
    Write-Bad ('准备 Python 环境失败：' + $_.Exception.Message)
    $info = $null
}
if (-not $info) {
    Write-Bad '无法准备 Python 运行环境。'
    Write-Host '  办法一：手动安装 Python 3.11+（https://www.python.org/downloads/，安装时勾选 Add python.exe to PATH）后重试。'
    Write-Host '  办法二：检查网络后重试（需要下载约 15 MB 的 uv 与独立 Python 运行时）。'
    Write-Host '  办法三：改用 GitHub Releases 的便携版 zip（自带 Python 与离线依赖）。'
    exit 1
}

$pyPrefix = @($info.Prefix)
if ($info.Kind -eq 'system') {
    $pyVer = & $info.Exe @pyPrefix -c "import sys; print('.'.join(map(str, sys.version_info[:3])))"
    Write-Info ("使用系统 Python：{0} (Python {1})" -f $info.Exe, $pyVer)
}

$bootArgs = @()
$hasWhl = $false
if (Test-Path -LiteralPath $WheelsDir) {
    $hasWhl = @(Get-ChildItem -LiteralPath $WheelsDir -Filter '*.whl' -ErrorAction SilentlyContinue).Count -gt 0
}
if ((Test-Path -LiteralPath $BundledPy) -and $hasWhl) {
    $bootArgs += @('--offline', '--wheel-dir', $WheelsDir)
    Write-Info '检测到便携离线包（portable\python + wheels\），本次使用离线安装（无需联网）'
}

if ($env:WHALETALK_LAUNCHER_PREPARE_ONLY -eq '1') {
    Write-Ok ("环境准备完成：{0}（{1}）" -f $info.Exe, $info.Kind)
    exit 0
}

$bootstrap = Join-Path $Root 'bootstrap.py'
$all = @($bootstrap) + $bootArgs + @($Rest | Where-Object { $_ })
Write-Info ("启动引导：{0} {1}" -f $info.Exe, ($all -join ' '))
& $info.Exe @pyPrefix @all
$rc = $LASTEXITCODE
if ($rc -ne 0) {
    Write-Bad "启动未完成（退出码 $rc）。请查看上方日志；重新双击「启动鲸语.cmd」可重试。"
}
exit $rc
