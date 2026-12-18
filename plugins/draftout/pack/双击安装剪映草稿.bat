@echo off
rem ASCII only on purpose. All Chinese text lives in _setup\install.ps1 (UTF-8 with BOM).
set "JY_PKG_DIR=%~dp0"
if not exist "%~dp0_setup\install.ps1" goto nops
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0_setup\install.ps1"
set "JY_RC=%errorlevel%"
goto done
:nops
echo The _setup folder is missing. Please unzip the whole package first, do not move this bat alone.
set "JY_RC=1"
:done
if not defined JY_NO_PAUSE pause
exit /b %JY_RC%
