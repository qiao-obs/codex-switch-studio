@echo off
chcp 65001 >nul
setlocal
set "STUDIO_DIR=%~dp0"
where pwsh >nul 2>&1
if %errorlevel%==0 (
    pwsh -NoProfile -ExecutionPolicy Bypass -File "%STUDIO_DIR%install-shortcut.ps1"
) else (
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%STUDIO_DIR%install-shortcut.ps1"
)
echo.
pause
exit /b %errorlevel%
