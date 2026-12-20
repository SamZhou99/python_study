@echo off
cd /d "%~dp0"
title 停止复盘选股工具
echo.

set FOUND=0
for /f "tokens=5" %%p in ('netstat -ano ^| findstr /r /c:":8000 .*LISTENING"') do (
    echo   结束进程 PID=%%p
    taskkill /f /pid %%p >nul 2>&1
    set FOUND=1
)

if "%FOUND%"=="0" (
    echo   没有进程在监听 8000，服务本来就是停的。
) else (
    echo   服务已停止。
)

echo.
pause