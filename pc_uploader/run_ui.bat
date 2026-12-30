@echo off
title BKApexMusic PC Web UI (Port 8787)
chcp 65001 >nul
cd /d "%~dp0"

if not exist "venv\Scripts\python.exe" (
    echo Chua cai moi truong. Hay chay setup.ps1 truoc!
    pause
    exit /b 1
)

REM Neu server da dang chay o port 8787 thi chi mo trinh duyet
netstat -ano | findstr ":8787 " | findstr "LISTENING" >nul
if %errorlevel%==0 (
    echo BKApexMusic dang chay san tai http://127.0.0.1:8787
    start "" "http://127.0.0.1:8787"
    timeout /t 2 >nul
    exit /b 0
)

echo Dang khoi dong BKApexMusic PC Web UI tai http://127.0.0.1:8787 ...
echo (Dong cua so nay de tat server)
echo.
"venv\Scripts\python.exe" web_ui.py --port 8787
pause
