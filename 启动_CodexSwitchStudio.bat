@echo off
chcp 65001 >nul
setlocal
set "PYTHONUTF8=1"
set "STUDIO_DIR=%~dp0"

where pythonw >nul 2>&1
if %errorlevel%==0 (
    start "" /D "%STUDIO_DIR%" pythonw "%STUDIO_DIR%server.py"
    exit /b 0
)
where pyw >nul 2>&1
if %errorlevel%==0 (
    start "" /D "%STUDIO_DIR%" pyw "%STUDIO_DIR%server.py"
    exit /b 0
)
where python >nul 2>&1
if %errorlevel%==0 (
    start "" /min /D "%STUDIO_DIR%" python "%STUDIO_DIR%server.py"
    exit /b 0
)
where py >nul 2>&1
if %errorlevel%==0 (
    start "" /min /D "%STUDIO_DIR%" py "%STUDIO_DIR%server.py"
    exit /b 0
)

echo [Codex Switch Studio] 未检测到 Python 3.11+，请先安装 Python 并勾选 Add to PATH。
pause
exit /b 1
