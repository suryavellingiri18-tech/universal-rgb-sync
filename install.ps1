param(
    [string]$TaskName = "UniversalRGBSync",
    [string]$Backend = "auto"
)

$RepoDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PythonW = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
if (-not $PythonW) {
    $PyLauncher = (Get-Command pyw.exe -ErrorAction SilentlyContinue).Source
    if ($PyLauncher) {
        $PythonW = $PyLauncher
    } else {
        throw "pythonw.exe not found in PATH. Install Python 3.11+ and add it to PATH."
    }
}

Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" |
    Where-Object { $_.CommandLine -like "*universal-rgb-sync*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }

$Action = New-ScheduledTaskAction `
    -Execute $PythonW `
    -Argument "`"$RepoDir\main.py`" --backend $Backend" `
    -WorkingDirectory $RepoDir

$Trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERNAME"

$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Days 0) `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 1)

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Settings $Settings `
    -RunLevel Highest `
    -Force | Out-Null

Start-ScheduledTask -TaskName $TaskName
Write-Host "Installed and started '$TaskName' from $RepoDir (backend=$Backend)."