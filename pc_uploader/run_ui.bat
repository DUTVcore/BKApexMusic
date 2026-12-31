@echo off
title BKApexMusic PC Web UI (Port 8787)
chcp 65001 >nul
cd /d "%~dp0"

if not exist "venv\Scripts\python.exe" (
    echo Chua cai moi truong. Hay chay setup.ps1 truoc!
    pause
    exit /b 1
)

REM Neu server da dang chay o port 8787: kiem tra xem co phai ban moi (chapters_v2) khong
netstat -ano | findstr ":8787 " | findstr "LISTENING" >nul
if %errorlevel%==0 (
    curl -s --max-time 2 http://127.0.0.1:8787/api/health | findstr "chapters_v2" >nul
    if %errorlevel%==0 (
        echo BKApexMusic dang chay san tai http://127.0.0.1:8787
        start "" "http://127.0.0.1:8787/?v=1.2.1"
        timeout /t 2 >nul
        exit /b 0
    )
    echo Phat hien phien ban Web UI cu dang chay tren cong 8787 - dang tu dong khoi dong lai ban moi...
    for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":8787 " ^| findstr "LISTENING"') do (
        taskkill /F /PID %%a >nul 2>&1
    )
    timeout /t 1 >nul
)

echo Dang khoi dong BKApexMusic PC Web UI v1.2.1 tai http://127.0.0.1:8787 ...
echo (Dong cua so nay de tat server)
echo.
"venv\Scripts\python.exe" web_ui.py --port 8787
pause
