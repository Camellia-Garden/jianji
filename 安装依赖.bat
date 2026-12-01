@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" goto local_python
if defined JY_PYTHON goto chosen_python
py -3.12 -c "import sys; sys.exit(sys.maxsize <= 2**32)" >nul 2>nul
if not errorlevel 1 goto py312
py -3.11 -c "import sys; sys.exit(sys.maxsize <= 2**32)" >nul 2>nul
if not errorlevel 1 goto py311
python -c "import sys; sys.exit(sys.maxsize <= 2**32 or sys.version_info[:2] not in ((3,11),(3,12)))" >nul 2>nul
if not errorlevel 1 goto path_python
echo 请先安装 64 位 Python 3.11 或 3.12，然后重新运行本脚本。
echo 下载地址：https://www.python.org/downloads/windows/
set "INSTALL_EXIT=1"
goto done

:local_python
".venv\Scripts\python.exe" -X utf8 tools\setup_windows.py %*
goto result
:chosen_python
"%JY_PYTHON%" -X utf8 tools\setup_windows.py %*
goto result
:py312
py -3.12 -X utf8 tools\setup_windows.py %*
goto result
:py311
py -3.11 -X utf8 tools\setup_windows.py %*
goto result
:path_python
python -X utf8 tools\setup_windows.py %*
:result
set "INSTALL_EXIT=%errorlevel%"
:done
if not defined FENJING_SETUP_NONINTERACTIVE pause
exit /b %INSTALL_EXIT%
