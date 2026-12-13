param(
    [string]$TaskName = "UniversalRGBSync",
    [ValidateSet("auto", "clevo", "asus", "lenovo", "lamparray", "openrgb")]
    [string]$Backend = "auto"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ScriptPath = $MyInvocation.MyCommand.Path
if (-not $ScriptPath) {
    throw "Cannot resolve script directory when not running from a script file."
}
$RepoDir = Split-Path -Parent $ScriptPath
$EntryScript = Join-Path $RepoDir "main.py"
if (-not (Test-Path -LiteralPath $EntryScript -PathType Leaf)) {
    throw "Entry script not found at '$EntryScript'."
}

$PythonW = $null
foreach ($cmdName in @("pythonw.exe", "pyw.exe")) {
    $cmd = Get-Command $cmdName -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($cmd -and $cmd.Source -and (Test-Path -LiteralPath $cmd.Source -PathType Leaf)) {
        $PythonW = $cmd.Source
        break
    }
}

if (-not $PythonW) {
    throw "pythonw.exe or pyw.exe not found. Install Python 3.11+ and ensure pythonw.exe is available."
}

$NormalizedPythonW = $PythonW.ToLowerInvariant().Replace("/", "\")
if ($NormalizedPythonW -like "*\appdata\local\temp\*" -or $NormalizedPythonW -like "*\temp\*") {
    throw "Refusing to use pythonw executable from a temporary directory: '$PythonW'."
}

Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue

$EscapedRepo = [regex]::Escape($RepoDir)
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" -ErrorAction SilentlyContinue |
    Where-Object {
        $_.CommandLine -and
        ($_.CommandLine -match $EscapedRepo) -and
        ($_.CommandLine -match "(?i)main\.py")
    } |
    ForEach-Object {
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }

$Action = New-ScheduledTaskAction `
    -Execute $PythonW `
    -Argument "`"$EntryScript`" --backend $Backend" `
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
Write-Host "Installed and started '$TaskName' from '$RepoDir' using '$PythonW' (backend=$Backend)."
