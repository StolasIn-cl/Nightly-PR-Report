@echo off
:: ============================================================
:: Compatibility entry point for an older Windows NightlyPR-Cleanup task.
:: The unified CI evidence publishers own PR evidence retention.
:: ============================================================
setlocal

set "NR_DIR=%~dp0.."
set "LOG=%NR_DIR%\cleanup.log"

echo [%DATE% %TIME%] Cleanup retired. Unified CI owns PR evidence retention. >> "%LOG%"
exit /b 0
