@echo off
cd /d "%~dp0"
title 复盘选股工具（后台）

netstat -ano | findstr /r /c:":8000 .*LISTENING" >nul
if not errorlevel 1 (
    echo   服务已经在运行：http://127.0.0.1:8000
    start "" http://127.0.0.1:8000
    ping -n 5 127.0.0.1 >nul
    exit /b 0
)

python -c "import fastapi,uvicorn,pydantic" >nul 2>&1
if errorlevel 1 (
    echo   缺少依赖，正在安装...
    python -m pip install -r requirements.txt
)

for /f "delims=" %%i in ('python -c "import sys;print(sys.executable)"') do set PYEXE=%%i
if not exist logs mkdir logs

echo   正在后台启动...
powershell -NoProfile -Command "Start-Process -FilePath '%PYEXE%' -ArgumentList '-m','uvicorn','webapp.main:app','--host','0.0.0.0','--port','8000' -WorkingDirectory '%CD%' -RedirectStandardOutput 'logs\svc.out.log' -RedirectStandardError 'logs\svc.err.log' -WindowStyle Hidden"

ping -n 7 127.0.0.1 >nul

netstat -ano | findstr /r /c:":8000 .*LISTENING" >nul
if errorlevel 1 (
    echo   启动失败，查看日志：logs\svc.err.log
    echo.
    pause
    exit /b 1
)

echo   已后台运行，关掉本窗口不影响服务。
echo   日志  logs\svc.out.log
echo   停止  运行「停止服务.bat」
echo.
start "" http://127.0.0.1:8000
ping -n 5 127.0.0.1 >nul