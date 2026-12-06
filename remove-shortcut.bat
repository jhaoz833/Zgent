@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo.
echo   Zgent - remove desktop shortcut
echo.

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-shortcut.ps1" -Mode Uninstall
if errorlevel 1 (
  echo.
  echo [ERROR] Failed to remove the shortcut.
  pause
  exit /b 1
)

echo.
echo   Done. The shortcut was removed (the program files are untouched).
pause
