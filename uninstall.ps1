param(
    [string]$TaskName = "UniversalRGBSync"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ScriptPath = $MyInvocation.MyCommand.Path
$RepoDir = if ($ScriptPath) { Split-Path -Parent $ScriptPath } else { (Get-Location).Path }

Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue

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

Write-Host "Removed scheduled task '$TaskName' and stopped running instances for '$RepoDir'."
