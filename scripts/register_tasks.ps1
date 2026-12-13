<#
.SYNOPSIS
    Register the NightlyPR-Fetch Windows Scheduled Task.
    Run once on any new machine. Requires Administrator privileges.
    The task fires Tuesday through Saturday, matching the Codex
    report automations, since the report covers the previous day's PRs and only
    Monday-Friday activity needs to be reported (Tue = Mon's PRs, ...,
    Sat = Fri's PRs).

.PARAMETER FetchTime
    Tuesday-Friday run time for run_fetch.bat (default: 07:30).

.PARAMETER SaturdayFetchTime
    Saturday run time for run_fetch.bat (default: 19:30).

.PARAMETER FetchOnly
    Update only the existing fetch task's triggers. Preserve its settings,
    actions and principal.

.EXAMPLE
    # Default times — run from the Nightly-PR-Report root:
    powershell -ExecutionPolicy Bypass -File scripts\register_tasks.ps1

    # Custom times:
    powershell -ExecutionPolicy Bypass -File scripts\register_tasks.ps1 -FetchTime "08:30"

.NOTES
    The task runs as the current logged-in user, using that user's Git and
    GitHub CLI credentials. The unified CI publishes and expires PR evidence.
#>
param(
    [string]$FetchTime   = "07:30",
    [string]$SaturdayFetchTime = "19:30",
    [switch]$FetchOnly
)

$ErrorActionPreference = "Stop"

# Nightly-PR-Report root is the parent of scripts/
$NRDir      = Split-Path -Parent $PSScriptRoot
$FetchBat   = Join-Path $NRDir "scripts\run_fetch.bat"

$fetchTrigger = @(
    New-ScheduledTaskTrigger -Weekly -DaysOfWeek @("Tuesday", "Wednesday", "Thursday", "Friday") -At $FetchTime
    New-ScheduledTaskTrigger -Weekly -DaysOfWeek Saturday -At $SaturdayFetchTime
)

if ($FetchOnly) {
    Get-ScheduledTask -TaskName "NightlyPR-Fetch" -ErrorAction Stop | Out-Null
    Set-ScheduledTask -TaskName "NightlyPR-Fetch" -Trigger $fetchTrigger | Out-Null
    Write-Host "[OK] Updated NightlyPR-Fetch @ $FetchTime (Tue-Fri), $SaturdayFetchTime (Sat)"
    return
}

Write-Host ""
Write-Host "Nightly-PR-Report: $NRDir"
Write-Host "Fetch bat        : $FetchBat"
Write-Host ""

if (-not (Test-Path -LiteralPath $FetchBat -PathType Leaf)) {
    throw "Missing fetch script: $FetchBat"
}

$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 10) `
    -MultipleInstances  IgnoreNew

# ── NightlyPR-Fetch ──────────────────────────────────────────────────────────
$fetchAction  = New-ScheduledTaskAction `
    -Execute  "cmd.exe" `
    -Argument "/c `"$FetchBat`""

Register-ScheduledTask `
    -TaskName    "NightlyPR-Fetch" `
    -Description "Fetch unified CI data and GitHub PR metadata at $FetchTime Tue-Fri and $SaturdayFetchTime Sat; Friday full rebuild publication required" `
    -Action      $fetchAction `
    -Trigger     $fetchTrigger `
    -Settings    $settings `
    -RunLevel    Highest `
    -Force | Out-Null

Write-Host "[OK] Registered NightlyPR-Fetch   @ $FetchTime (Tue-Fri), $SaturdayFetchTime (Sat)"

Write-Host ""
Write-Host "Done. Open Task Scheduler to verify, or test immediately:"
Write-Host "  Start-ScheduledTask -TaskName NightlyPR-Fetch"
