@echo off
setlocal
chcp 65001 >nul
title 停止 AI 剪辑工作台
cd /d "%~dp0"
set "FENJING_STOP_CHECK=%~1"
if not defined FENJING_PORT set "FENJING_PORT=8765"
echo 正在查找 AI 剪辑服务...
echo.
powershell.exe -NoLogo -NoProfile -Command ^
  "$ErrorActionPreference = 'Stop';" ^
  "try {" ^
  "  $port = [int]$env:FENJING_PORT;" ^
  "  $listeners = @(Get-NetTCPConnection -State Listen -ErrorAction Stop | Where-Object { $_.LocalPort -eq $port });" ^
  "  if ($listeners.Count -eq 0) { Write-Host 'AI 剪辑服务没有运行，无需停止。'; exit 0 };" ^
  "  $serviceIds = @($listeners | Select-Object -ExpandProperty OwningProcess -Unique);" ^
  "  if ($serviceIds.Count -ne 1) { throw '端口对应多个进程，无法确定剪辑服务，未执行停止。' };" ^
  "  $serviceId = $serviceIds[0];" ^
  "  $service = Get-CimInstance Win32_Process -Filter ('ProcessId = ' + $serviceId);" ^
  "  if (!$service -or $service.CommandLine -notmatch '(?:^|\s)-m\s+app\.server(?:\s|$)') { throw '该端口不是剪辑服务，未执行停止。' };" ^
  "  $base = 'http://127.0.0.1:' + $port;" ^
  "  $healthResponse = Invoke-WebRequest -UseBasicParsing -Uri ($base + '/api/health') -TimeoutSec 5;" ^
  "  $health = [Text.Encoding]::UTF8.GetString($healthResponse.RawContentStream.ToArray()) | ConvertFrom-Json;" ^
  "  if ($health.app -ne 'fenjing' -or $health.root -ine (Get-Location).Path) { throw '服务不属于当前项目目录，未执行停止。' };" ^
  "  if ($env:FENJING_STOP_CHECK -eq '--check') { Write-Host ('检查通过：AI 剪辑服务 PID ' + $serviceId + '，本次仅检查，没有停止。'); exit 0 };" ^
  "  if ($health.active_conversations -gt 0) { throw '还有对话指令正在执行，请等待完成后再停止服务。' };" ^
  "  $jobs = Invoke-RestMethod -Uri ($base + '/api/drama/jobs') -TimeoutSec 5;" ^
  "  $active = @($jobs.jobs | Where-Object { $_.status -in @('running', 'queued', 'cancelling') });" ^
  "  if ($active.Count -gt 0) { throw '仍有剪辑任务在运行或排队，请先在网页任务面板停止任务，再运行此脚本。' };" ^
  "  $target = Get-Process -Id $serviceId -ErrorAction Stop;" ^
  "  if ($target.Path -ine $service.ExecutablePath -or [Math]::Abs(($target.StartTime - $service.CreationDate).TotalSeconds) -gt 1) { throw '服务进程已变化，未执行停止，请重新运行。' };" ^
  "  Stop-Process -InputObject $target -ErrorAction Stop;" ^
  "  if (!$target.WaitForExit(10000)) { throw '等待进程退出超时，请检查任务管理器。' };" ^
  "  Write-Host ('已停止 AI 剪辑服务，PID ' + $serviceId + '。');" ^
  "  Write-Host '需要重新启动时，双击 启动AI剪辑.bat。';" ^
  "  exit 0;" ^
  "} catch { Write-Host ('停止未完成：' + $_.Exception.Message) -ForegroundColor Red; exit 1 }"
set "stopExit=%errorlevel%"
echo.
if /i "%~1"=="--check" exit /b %stopExit%
pause
exit /b %stopExit%
