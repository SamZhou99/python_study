@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo [ERROR] Virtual environment .venv not found.
  echo Please run in this folder:
  echo   py -3 -m venv .venv
  echo   .venv\Scripts\python -m pip install -r requirements.txt
  pause
  exit /b 1
)

if not "%~1"=="" (
  ".venv\Scripts\python.exe" "%~dp0main.py" %*
  pause
  exit /b %errorlevel%
)

set "URLS="
set "Q="
set "A="
set "P="
echo ==========================================
echo        YouTube Video Downloader (yt-dlp)
echo ==========================================
set /p "URLS=Paste YouTube URL(s), separated by spaces: "
if "%URLS%"=="" (
  echo No URL entered, exit.
  pause
  exit /b 0
)
set /p "Q=Quality [best/2160p/1440p/1080p/720p/480p/360p] (Enter for best): "
set /p "A=Audio only? mp3/m4a/wav/flac (Enter to skip): "
set /p "P=Proxy URL (e.g. http://127.0.0.1:7899, Enter to skip): "

set "ARGS="
if not "%Q%"=="" set "ARGS=%ARGS% -q %Q%"
if not "%A%"=="" set "ARGS=%ARGS% -x --audio-format %A%"
if not "%P%"=="" set "ARGS=%ARGS% --proxy %P%"

".venv\Scripts\python.exe" "%~dp0main.py" %ARGS% %URLS%
echo.
pause