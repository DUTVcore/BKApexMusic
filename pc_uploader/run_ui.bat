@echo off
cd /d "%~dp0"
if not exist "venv\Scripts\python.exe" (
    echo Chua cai moi truong. Chay setup.ps1 truoc!
    pause
    exit /b 1
)
echo Dang khoi dong BKApexMusic PC Web UI...
venv\Scripts\python.exe web_ui.py
pause
