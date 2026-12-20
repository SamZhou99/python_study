@echo off
chcp 65001 >nul
cd /d "%~dp0"

REM 优先使用固定路径的 Python 3.14，找不到则回退系统 PATH 中的 python
set "PY=D:\Users\123\AppData\Local\Programs\Python\Python314\python.exe"
if not exist "%PY%" set "PY=python"

set "APP_NAME=B站资源下载器"

echo [1/3] 检查并安装 PyInstaller...
"%PY%" -m pip install --upgrade pyinstaller -i https://mirrors.aliyun.com/pypi/simple/
if errorlevel 1 goto :err

echo.
echo [2/3] 开始打包（单文件、无控制台窗口）...
"%PY%" -m PyInstaller --noconfirm --clean --onefile --windowed --name "%APP_NAME%" main.py
if errorlevel 1 goto :err

echo.
echo [3/3] 打包完成！
echo EXE 位置：%~dp0dist\%APP_NAME%.exe
echo.
echo 提示：ffmpeg 为外部依赖，需保证在系统 PATH 中，或沿用 bilibili.py 内的备用路径。
pause
exit /b 0

:err
echo.
echo 构建失败，请向上滚动查看错误信息。
pause
exit /b 1
