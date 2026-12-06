@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo.
echo   Zgent - create desktop shortcut
echo.

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-shortcut.ps1" -Target "%~dp0Zgent.exe"
if errorlevel 1 (
  echo.
  echo [ERROR] Failed to create the shortcut.
  pause
  exit /b 1
)

echo.
echo   Done. Zgent is now on your desktop and in the Start menu.
pause
