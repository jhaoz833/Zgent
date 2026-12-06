@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo.
echo   Zgent Desktop - build
echo   (packaging -> self test -> distribution zip)
echo.

where python >nul 2>nul
if errorlevel 1 (
  echo [ERROR] Python not found.
  echo Install Python 3.11+ from https://www.python.org/downloads/
  pause
  exit /b 1
)

python build_windows.py %*
if errorlevel 1 (
  echo.
  echo [ERROR] Build or self test failed. See the output above.
  pause
  exit /b 1
)

echo.
echo   Done.
echo   App: dist\Zgent\Zgent.exe
echo   Zip: dist\Zgent-*-win-x64.zip
pause
