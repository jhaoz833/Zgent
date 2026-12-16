@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo.
echo   Zgent Dev - live UI preview (no packaging needed)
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

echo   Open http://127.0.0.1:8765 in your browser.
echo   Edit zgent\web\*  - browser reloads automatically.
echo   Edit zgent\*.py   - service restarts and page reloads.
echo   Keep this window open. Press Ctrl+C to stop.
echo.
python -m zgent.devrun %*
pause
