@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo.
echo   Zgent Dev - LAN preview for phone / tablet (same Wi-Fi)
echo.

where python >nul 2>nul
if errorlevel 1 (
  echo [ERROR] Python not found.
  echo Install Python 3.11+ from https://www.python.org/downloads/
  echo Remember to check "Add Python to PATH" during installation.
  pause
  exit /b 1
)

python -c "import httpx" >nul 2>nul
if errorlevel 1 (
  echo Installing dependency httpx...
  python -m pip install "httpx>=0.27"
)

echo   PC browser   : http://127.0.0.1:8765
echo   Phone/tablet : see the LAN address printed below (same Wi-Fi, log in with your local account)
echo   Keep this window open. Press Ctrl+C to stop.
echo.
python -m zgent.devrun --lan %*
pause
