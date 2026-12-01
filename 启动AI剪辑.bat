@echo off
setlocal
chcp 65001 >nul
title AI 自动剪辑
cd /d "%~dp0"
echo 正在启动 AI 自动剪辑工作台...
if not exist ".venv\Scripts\python.exe" goto install
if not exist ".deps\installed" goto install
goto run
:install
  set FENJING_SETUP_NONINTERACTIVE=1
  call "%~dp0安装依赖.bat"
  if errorlevel 1 goto failed
:run
".venv\Scripts\python.exe" -X utf8 -B -m app.server --open
if not errorlevel 1 exit /b 0
:failed
echo 启动未完成，请查看上方报错。可重新运行安装依赖.bat。
pause
exit /b 1
