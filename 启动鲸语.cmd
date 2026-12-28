@echo off
rem WhaleTalk one-click launcher (double-click me).
rem All logic and Chinese messages live in tools\bootstrap_windows.ps1.
setlocal
chcp 65001 >nul
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\bootstrap_windows.ps1" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  if not "%WHALETALK_NO_PAUSE%"=="1" pause
)
exit /b %RC%
