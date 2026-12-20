@echo off
setlocal
cd /d "%~dp0"

rem ---- python interpreter (edit here if you move python) ----
set "PY=D:\Users\123\AppData\Local\Programs\Python\Python314\python.exe"
if not exist "%PY%" (
    where python >nul 2>nul
    if errorlevel 1 (
        echo [ERROR] Python not found. Install it or edit PY= in this file.
        pause
        exit /b 1
    )
    set "PY=python"
)

if not exist "data\stock.db" (
    echo [ERROR] data\stock.db not found. Run the warehouse update first.
    pause
    exit /b 1
)

echo Starting next-day predictor ...
echo   python : %PY%
echo   folder : %CD%
echo.
"%PY%" predict_gui.py
set "RC=%errorlevel%"
if not "%RC%"=="0" (
    echo.
    echo [ERROR] exit code %RC%
    pause
)
endlocal