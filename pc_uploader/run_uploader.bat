@echo off
REM Chạy tay PC Uploader.
REM   - Double-click: xử lý toàn bộ link trong data\links_queue.txt
REM   - Kéo link vào: run_uploader.bat https://youtu.be/xxxx https://www.tiktok.com/...
chcp 65001 >nul
cd /d "%~dp0"
if not exist "venv\Scripts\python.exe" (
    echo Chua cai dat. Hay chay setup.ps1 truoc.
    pause
    exit /b 1
)
"venv\Scripts\python.exe" uploader.py run %*
echo.
pause
