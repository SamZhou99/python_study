@echo off
chcp 65001 >nul
cd /d "%~dp0"

REM 优先使用固定路径的 Python 3.14，找不到则回退系统 PATH 中的 python
set "PY=D:\Users\123\AppData\Local\Programs\Python\Python314\python.exe"
if not exist "%PY%" set "PY=python"

echo 正在启动 B 站资源下载器...
echo.
"%PY%" main.py

if errorlevel 1 (
    echo.
    echo 程序异常退出，按任意键关闭窗口...
    pause >nul
)
