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
set "NAME=NextDayPredict"

echo [1/3] checking PyInstaller ...
"%PY%" -m PyInstaller --version >nul 2>nul
if errorlevel 1 (
    echo       not installed, installing ...
    "%PY%" -m pip install --upgrade pyinstaller
    if errorlevel 1 (
        echo [ERROR] pip install pyinstaller failed. Check your network / mirror.
        pause
        exit /b 1
    )
)

echo [2/3] building onefile exe (3-8 minutes, be patient) ...
"%PY%" -m PyInstaller --noconfirm --clean --onefile --windowed ^
    --name %NAME% ^
    --collect-all xgboost ^
    --hidden-import sklearn.ensemble._hist_gradient_boosting ^
    predict_gui.py
if errorlevel 1 (
    echo [ERROR] build failed, see the log above.
    pause
    exit /b 1
)

echo [3/3] moving exe to this folder ...
if exist "%NAME%.exe" del /q "%NAME%.exe"
move /y "dist\%NAME%.exe" "%NAME%.exe" >nul
if not exist "%NAME%.exe" (
    echo [ERROR] dist\%NAME%.exe not found.
    pause
    exit /b 1
)

echo.
echo Build OK: %CD%\%NAME%.exe
echo Keep it in this folder, it reads data\stock.db and data\model\ beside itself.
pause
endlocal