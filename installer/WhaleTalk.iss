; 鲸语 WhaleTalk · Windows 安装包（Inno Setup 6.5+ / 7.x）
; 由 .github/workflows/release.yml 调用：
;   ISCC.exe /DMyAppVersion=<版本> /DStageDir=<暂存目录> /DUvExe=<uv.exe> /O<输出目录> installer\WhaleTalk.iss
;
; 安装包内容 = 便携版全部文件（源码 + 预构建 webui\dist + 离线 wheels\ + 独立 Python 3.12）
;            + .installed 标记（启用「程序与用户数据分离」：数据/配置落 %LOCALAPPDATA%\WhaleTalk）
; 安装时：随包 Python 建 .venv → 随包 uv 离线装 34 项依赖（uv 不可用则回退 pip）→ 完成页可直接启动。
; 卸载：只删程序目录（含 .venv）；用户数据 %LOCALAPPDATA%\WhaleTalk 保留，不删用户数据。

#ifndef MyAppVersion
  #define MyAppVersion "0.0.0"
#endif
#ifndef StageDir
  #define StageDir "..\stage"
#endif
#ifndef UvExe
  #define UvExe "..\uv.exe"
#endif

[Setup]
AppId={{6C1E9E6B-2B7A-4F5C-9E0D-6A5B8E2F7C41}
AppName=鲸语 WhaleTalk
AppVersion={#MyAppVersion}
AppVerName=鲸语 WhaleTalk {#MyAppVersion}
AppPublisher=WhaleTalk
AppPublisherURL=https://whaletalk.top/
AppSupportURL=https://github.com/pythonshiyi/WhaleTalk/issues
AppUpdatesURL=https://github.com/pythonshiyi/WhaleTalk/releases
DefaultDirName={localappdata}\Programs\WhaleTalk
DefaultGroupName=鲸语 WhaleTalk
DisableProgramGroupPage=yes
DisableStartupPrompt=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=WhaleTalk-Setup-{#MyAppVersion}
SetupIconFile=..\app.ico
UninstallDisplayIcon={app}\app.ico
UninstallDisplayName=鲸语 WhaleTalk
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
CloseApplications=no
RestartApplications=no
SetupLogging=yes

[Languages]
Name: "chinesesimplified"; MessagesFile: "ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: checkedonce

[Files]
; 便携版全部内容；排除测试、前端源码（dist 已预构建）、安装器自身、随包 Python 的测试/教程目录以瘦身
Source: "{#StageDir}\*"; DestDir: "{app}"; Excludes: "tests\*,webui\src\*,webui\tests\*,webui\node_modules\*,installer\*,portable\python\Lib\test\*,portable\python\Lib\idlelib\*,portable\python\Lib\turtledemo\*,portable\python\Doc\*"; Flags: ignoreversion recursesubdirs createallsubdirs
; 安装版标记：启用 %LOCALAPPDATA%\WhaleTalk 数据/配置布局（首次启动自动迁移旧数据）
Source: "installed.marker"; DestDir: "{app}"; DestName: ".installed"; Flags: ignoreversion
; 安装阶段临时使用 uv（装完自动删除；缺失/失败时 [Run] 会回退到 pip 离线安装）
Source: "{#UvExe}"; DestDir: "{app}\_setup"; Flags: ignoreversion deleteafterinstall

[Icons]
Name: "{autoprograms}\鲸语 WhaleTalk"; Filename: "{app}\启动鲸语.cmd"; Parameters: "--no-shortcuts"; WorkingDir: "{app}"; IconFilename: "{app}\app.ico"; Comment: "启动 鲸语 WhaleTalk"
Name: "{autoprograms}\卸载 鲸语 WhaleTalk"; Filename: "{uninstallexe}"
Name: "{autodesktop}\鲸语 WhaleTalk"; Filename: "{app}\启动鲸语.cmd"; Parameters: "--no-shortcuts"; WorkingDir: "{app}"; IconFilename: "{app}\app.ico"; Comment: "启动 鲸语 WhaleTalk"; Tasks: desktopicon

[Run]
; 1) 随包 Python 建 .venv（ensurepip 自带 pip，全程离线，约 5 秒）
Filename: "{app}\portable\python\python.exe"; Parameters: "-m venv ""{app}\.venv"""; WorkingDir: "{app}"; StatusMsg: "正在创建离线运行环境…"; Flags: runhidden waituntilterminated
; 2) 随包 uv 离线安装 34 项依赖（秒级）
Filename: "{app}\_setup\uv.exe"; Parameters: "pip install --python ""{app}\.venv\Scripts\python.exe"" --offline --no-index --find-links ""{app}\wheels"" -r ""{app}\requirements.txt"""; WorkingDir: "{app}"; StatusMsg: "正在安装离线组件（约 10 秒）…"; Flags: runhidden waituntilterminated
; 3) 兜底：uv 缺失/失败时用 pip 离线安装（uv 成功时本步只是快速校验已满足，几秒完成）
Filename: "{app}\.venv\Scripts\python.exe"; Parameters: "-m pip install --no-index --find-links ""{app}\wheels"" -r ""{app}\requirements.txt"" --disable-pip-version-check --no-warn-script-location"; WorkingDir: "{app}"; StatusMsg: "正在校验离线组件…"; Flags: runhidden waituntilterminated
; 4) 完成页勾选「立即启动」（带 --no-shortcuts：快捷方式由安装包统一创建，避免重复）
Filename: "{app}\启动鲸语.cmd"; Parameters: "--no-shortcuts"; WorkingDir: "{app}"; Description: "{cm:LaunchProgram,鲸语 WhaleTalk}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; 卸载时清理安装期/运行期生成的目录与缓存（用户数据在 %LOCALAPPDATA%\WhaleTalk，不受影响）
Type: filesandordirs; Name: "{app}\.venv"
Type: filesandordirs; Name: "{app}\_setup"
Type: filesandordirs; Name: "{app}\__pycache__"
Type: filesandordirs; Name: "{app}"
