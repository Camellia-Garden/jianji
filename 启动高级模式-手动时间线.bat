@echo off
setlocal
chcp 65001 >nul
title 自动剪辑 · 高级模式（手动时间线）
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo 请先运行安装依赖.bat。
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -X utf8 -B -m app.main
if errorlevel 1 pause
