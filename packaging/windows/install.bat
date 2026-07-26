@echo off
REM PrintERP Bridge — Windows install script.
REM Registers the bundled printerp-bridge.exe as a Windows Service.
REM Requires Administrator (right-click > Run as administrator).

setlocal enabledelayedexpansion

REM Verify admin
net session >nul 2>&1
if errorlevel 1 (
    echo ERROR: Run this script as Administrator.
    echo Right-click install.bat and choose "Run as administrator".
    pause
    exit /b 1
)

REM Resolve absolute path to printerp-bridge.exe (must be in same folder as this script)
set SCRIPT_DIR=%~dp0
set BIN_PATH=%SCRIPT_DIR%printerp-bridge.exe
set INSTALL_DIR=%ProgramFiles%\PrintERP-Bridge

if not exist "%BIN_PATH%" (
    echo ERROR: printerp-bridge.exe not found in %SCRIPT_DIR%
    echo Make sure you extracted the entire zip before running install.bat.
    pause
    exit /b 1
)

echo Installing PrintERP Bridge to %INSTALL_DIR%
if not exist "%INSTALL_DIR%" mkdir "%INSTALL_DIR%"
copy /Y "%BIN_PATH%" "%INSTALL_DIR%\printerp-bridge.exe" >nul
if errorlevel 1 (
    echo ERROR: failed to copy binary.
    pause
    exit /b 1
)

REM Stop + delete existing service if present (idempotent install)
sc query PrintERPBridge >nul 2>&1
if not errorlevel 1 (
    echo Existing service found, stopping...
    sc stop PrintERPBridge >nul 2>&1
    timeout /t 3 /nobreak >nul
    sc delete PrintERPBridge >nul
)

echo Registering Windows Service "PrintERPBridge"
sc create PrintERPBridge ^
    binPath= "\"%INSTALL_DIR%\printerp-bridge.exe\"" ^
    DisplayName= "PrintERP Bridge" ^
    start= auto
if errorlevel 1 (
    echo ERROR: sc create failed.
    pause
    exit /b 1
)

sc description PrintERPBridge "Bridges local 3D printers to PrintERP cloud (https://edufacturing.com)"
sc failure PrintERPBridge reset= 86400 actions= restart/5000/restart/5000/restart/5000

echo Starting service...
sc start PrintERPBridge
if errorlevel 1 (
    echo WARNING: service registered but failed to start. Check Event Viewer or run printerp-bridge.exe manually to diagnose.
)

echo.
echo ============================================
echo  PrintERP Bridge installed successfully.
echo  Service: PrintERPBridge  (manage via services.msc)
echo  Logs:    Windows Event Viewer ^> Applications and Services Logs
echo.
echo  Next step:
echo    Open http://127.0.0.1:7770 in your browser and enter the 6-digit
echo    pairing code from PrintERP web UI.
echo ============================================
echo.

REM Open browser to the pairing UI
start "" "http://127.0.0.1:7770"

pause
