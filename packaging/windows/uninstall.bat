@echo off
REM PrintERP Bridge — Windows uninstall script.
REM Stops the service, removes registration, deletes binary.
REM DOES NOT delete ~/.printerp-bridge/config.toml (user's pairing state — preserve).

net session >nul 2>&1
if errorlevel 1 (
    echo ERROR: Run this script as Administrator.
    pause
    exit /b 1
)

set INSTALL_DIR=%ProgramFiles%\PrintERP-Bridge

sc query PrintERPBridge >nul 2>&1
if not errorlevel 1 (
    echo Stopping service...
    sc stop PrintERPBridge >nul 2>&1
    timeout /t 3 /nobreak >nul
    echo Removing service...
    sc delete PrintERPBridge >nul
)

if exist "%INSTALL_DIR%\printerp-bridge.exe" (
    echo Removing binary from %INSTALL_DIR%
    del /Q "%INSTALL_DIR%\printerp-bridge.exe"
    rmdir "%INSTALL_DIR%" 2>nul
)

echo.
echo PrintERP Bridge uninstalled.
echo (Pairing config preserved at %USERPROFILE%\.printerp-bridge\config.toml; delete manually if desired.)
echo.
pause
