# Tạo môi trường ảo Python và cài thư viện cho PC Uploader.
# Chạy: powershell -ExecutionPolicy Bypass -File setup.ps1
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

$python = Get-Command py -ErrorAction SilentlyContinue
if ($python) { $pyExe = 'py'; $pyArgs = @('-3') }
else {
    $python = Get-Command python -ErrorAction SilentlyContinue
    if (-not $python -or $python.Source -like '*WindowsApps*') {
        throw 'Chưa cài Python. Chạy: winget install Python.Python.3.12'
    }
    $pyExe = 'python'; $pyArgs = @()
}

if (-not (Test-Path 'venv\Scripts\python.exe')) {
    Write-Host 'Tạo môi trường ảo venv...'
    & $pyExe @pyArgs -m venv venv
}

Write-Host 'Cài thư viện...'
& 'venv\Scripts\python.exe' -m pip install --upgrade pip
& 'venv\Scripts\python.exe' -m pip install --upgrade -r requirements.txt

if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    Write-Warning 'Chưa thấy ffmpeg trong PATH. Cài bằng: winget install Gyan.FFmpeg (rồi mở lại terminal)'
}
if (-not (Get-Command deno -ErrorAction SilentlyContinue)) {
    Write-Warning 'Chưa thấy Deno. yt-dlp cần Deno để tải YouTube ổn định: winget install DenoLand.Deno'
}

Write-Host "`nXong! Bước tiếp theo: venv\Scripts\python.exe uploader.py login" -ForegroundColor Green
