@echo off
:: ============================================================
:: run_fetch.bat - Windows Task Scheduler, Tue-Fri 07:30, Sat 19:30
:: Reads unified CI data and GitHub PR metadata under the task's Windows user.
:: Optional manual arguments: YYYY-MM-DD [output JSON path].
:: Log -> Nightly-PR-Report\fetch.log
:: ============================================================
setlocal
set "GH_PROMPT_DISABLED=1"
set "GIT_TERMINAL_PROMPT=0"

set "NR_DIR=%~dp0.."
set "LOG=%NR_DIR%\fetch.log"
set "OUT=%~2"
if not defined OUT set "OUT=%NR_DIR%\nightly-report-data.json"

echo. >> "%LOG%"
echo ============================================================ >> "%LOG%"
echo [%DATE% %TIME%] run_fetch START >> "%LOG%"
echo. >> "%LOG%"

cd /d "%NR_DIR%" || exit /b 1
if "%~1"=="" (
    python scripts\get_nightly_report_data.py --yesterday --out "%OUT%" >> "%LOG%" 2>&1
) else (
    python scripts\get_nightly_report_data.py --date "%~1" --out "%OUT%" >> "%LOG%" 2>&1
)
set "EC=%ERRORLEVEL%"

echo. >> "%LOG%"
if %EC% neq 0 (
    echo [%DATE% %TIME%] FAILED  exit code=%EC% >> "%LOG%"
    echo ============================================================ >> "%LOG%"
    exit /b %EC%
)

echo [%DATE% %TIME%] SUCCESS >> "%LOG%"
echo ============================================================ >> "%LOG%"
exit /b 0
