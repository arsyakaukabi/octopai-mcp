@echo off
rem Installs octopai-mcp on Windows. Double-click this file, or run it in a terminal.
setlocal
cd /d "%~dp0"

where uv >nul 2>nul
if not errorlevel 1 goto install

echo This needs uv, a Python installer from https://docs.astral.sh/uv/
choice /c YN /m "Install it now"
if errorlevel 2 goto failed
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
set "PATH=%USERPROFILE%\.local\bin;%PATH%"
where uv >nul 2>nul
if errorlevel 1 (
    echo uv was not found. Open a new window and run this again.
    goto failed
)

:install
echo Installing...
uv sync --no-dev --quiet
if errorlevel 1 goto failed
uv run --no-sync octopai-setup
if errorlevel 1 goto failed
pause
exit /b 0

:failed
echo.
echo Setup did not finish.
pause
exit /b 1
