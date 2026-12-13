<#
.SYNOPSIS
    One-time local setup for the Nightly PR Report.

.DESCRIPTION
    Checks the current Windows user's GitHub CLI access, configures the
    repository and recipients, then registers the Windows Fetch task.
    Run this script from an elevated PowerShell window.
#>

$ErrorActionPreference = "Stop"

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Run this script from an Administrator PowerShell window."
}

$repoDir = Split-Path -Parent $PSScriptRoot
$setupScript = Join-Path $PSScriptRoot "setup_nightly_report.py"
$taskScript = Join-Path $PSScriptRoot "register_tasks.ps1"

$gitName = "CLT\stolas_in"
$gitEmail = "stolas_in@cyberlink.com"
$recipients = @(
    "Alexander_Wang@cyberlink.com",
    "Andrew_Liang@cyberlink.com",
    "Angus_Hung@cyberlink.com",
    "Eddy_Hsu@cyberlink.com",
    "Eleven_Lin@cyberlink.com",
    "HenryCH_Liu@cyberlink.com",
    "Joe_Wu@cyberlink.com",
    "leon_tsai@cyberlink.com",
    "Paxton_Hsu@cyberlink.com",
    "StevenLK_Liu@cyberlink.com",
    "Stolas_In@cyberlink.com",
    "WayneXY_Lin@cyberlink.com",
    "Yihsuan_Hsueh@cyberlink.com"
)
$reportRecipients = $recipients -join "; "

Write-Host "Nightly PR Report local setup"
Write-Host "Repository: $repoDir"
Write-Host "Git author: $gitName <$gitEmail>"
Write-Host "Outlook sender: Stolas_In@cyberlink.com (the account already signed in to Outlook Web)"
Write-Host "Recipients: $($recipients.Count)"

if (-not (Get-Command gh -ErrorAction SilentlyContinue)) {
    throw "Install GitHub CLI before setting up the report."
}

& gh api --hostname github.com --method GET 'repos/CyberLink-Team/promeo-pc-promeo/pulls' -f per_page=1 --silent
if ($LASTEXITCODE -ne 0) {
    throw "Use gh auth login --hostname github.com as the Windows task user and verify Promeo PR read access."
}

& python.exe $setupScript `
    --git-name $gitName `
    --git-email $gitEmail `
    --report-email $reportRecipients
if ($LASTEXITCODE -ne 0) {
    throw "Repository setup failed with exit code $LASTEXITCODE."
}

& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $taskScript
if ($LASTEXITCODE -ne 0) {
    throw "Windows Fetch task registration failed with exit code $LASTEXITCODE."
}

Get-ScheduledTask -TaskName "NightlyPR-Fetch" |
    Select-Object TaskName, State |
    Format-Table -AutoSize
