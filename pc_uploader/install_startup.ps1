# Đăng ký PC Uploader tự chạy ngầm mỗi khi đăng nhập Windows.
#   Cài:  powershell -ExecutionPolicy Bypass -File install_startup.ps1
#   Gỡ:   powershell -ExecutionPolicy Bypass -File install_startup.ps1 -Uninstall
param([switch]$Uninstall)

$ErrorActionPreference = 'Stop'
$taskName = 'ApexMusic Uploader'

if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Đã gỡ task '$taskName'."
    return
}

$dir = $PSScriptRoot
$pythonw = Join-Path $dir 'venv\Scripts\pythonw.exe'
if (-not (Test-Path $pythonw)) { throw 'Chưa có venv. Chạy setup.ps1 trước.' }

$action = New-ScheduledTaskAction -Execute $pythonw `
    -Argument "`"$dir\uploader.py`" run --auto" -WorkingDirectory $dir

# Đợi 2 phút sau khi đăng nhập để mạng kịp kết nối
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$trigger.Delay = 'PT2M'

$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -RunOnlyIfNetworkAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 4)

Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings `
    -Description 'ApexMusic: convert link nhạc trong hàng đợi sang MP3 và upload lên Google Drive' -Force | Out-Null

Write-Host "Đã đăng ký '$taskName' - sẽ tự chạy 2 phút sau mỗi lần đăng nhập Windows." -ForegroundColor Green
Write-Host "Xem log tại: $dir\data\uploader.log"
