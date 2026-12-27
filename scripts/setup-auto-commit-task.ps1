[CmdletBinding()]
param(
    [int]$IntervalMinutes = 45,
    [string]$Repository = (Split-Path -Parent $PSScriptRoot),
    [string]$TaskName = "The Ether - Auto Commit"
)

$ErrorActionPreference = "Stop"

if ($IntervalMinutes -le 0) {
    throw "IntervalMinutes must be greater than zero."
}

$Repository = (Resolve-Path -LiteralPath $Repository).Path
$CommitScript = Join-Path $PSScriptRoot "auto-commit.ps1"
if (-not (Test-Path -LiteralPath $CommitScript)) {
    throw "Could not find $CommitScript."
}

$PowerShell = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
$ActionArguments = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$CommitScript`" -Repository `"$Repository`""

$Action = New-ScheduledTaskAction -Execute $PowerShell -Argument $ActionArguments
$Trigger = New-ScheduledTaskTrigger `
    -Once `
    -At (Get-Date).AddMinutes($IntervalMinutes) `
    -RepetitionInterval (New-TimeSpan -Minutes $IntervalMinutes) `
    -RepetitionDuration ([TimeSpan]::MaxValue)
$Settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew
$Principal = New-ScheduledTaskPrincipal `
    -UserId "$env:USERDOMAIN\$env:USERNAME" `
    -LogonType S4U `
    -RunLevel Limited

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Settings $Settings `
    -Principal $Principal `
    -Description "Commit and push the-ether changes every $IntervalMinutes minutes when changes exist." `
    -Force | Out-Null

Write-Host "Scheduled '$TaskName' every $IntervalMinutes minutes."
Write-Host "The task commits and pushes only when repository changes exist."
