@echo off
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo [ERROR] Python not found. Please install Python 3.10+ first.
  pause
  exit /b 1
)

where ffmpeg >nul 2>nul
if errorlevel 1 (
  echo [ERROR] ffmpeg not found. Please install FFmpeg and add it to PATH.
  echo.
  echo No VPN option:
  echo   winget install -e --id Gyan.FFmpeg
  echo   or open https://getffmpeg.org/zh/
  echo.
  echo VPN option:
  echo   https://ffmpeg.org/download.html
  echo   https://www.gyan.dev/ffmpeg/builds/
  pause
  exit /b 1
)

where ffprobe >nul 2>nul
if errorlevel 1 (
  echo [ERROR] ffprobe not found. Please install FFmpeg and add it to PATH.
  echo.
  echo No VPN option:
  echo   winget install -e --id Gyan.FFmpeg
  echo   or open https://getffmpeg.org/zh/
  echo.
  echo VPN option:
  echo   https://ffmpeg.org/download.html
  echo   https://www.gyan.dev/ffmpeg/builds/
  pause
  exit /b 1
)

python -m pip show PyMuPDF >nul 2>nul
if errorlevel 1 (
  echo [INFO] Installing Python dependencies...
  python -m pip install -r requirements.txt
  if errorlevel 1 (
    echo [ERROR] Failed to install Python dependencies.
    pause
    exit /b 1
  )
)

python scripts\server.py
pause
