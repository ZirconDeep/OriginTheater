@echo off
rem One-click start: forwards to scripts\start.ps1 (arguments are passed through).
rem Options: -NoBrowser  do not open the browser
rem          -Rebuild    rebuild the frontend
(
    title OriginTheater
    setlocal EnableDelayedExpansion
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start.ps1" %*
    set "exit_code=!errorlevel!"
    if not "!exit_code!"=="0" (
        echo.
        echo OriginTheater did not exit cleanly ^(exit code !exit_code!^). Press any key to close.
        pause >nul
    )
    for %%E in (!exit_code!) do (
        endlocal
        exit /b %%E
    )
)
