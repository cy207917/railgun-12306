@echo off
rem ============================================================
rem  12306 grabber launcher (console menu)
rem  IMPORTANT: keep this file pure ASCII.
rem  cmd.exe reads .bat bytes as the console codepage (cp936 on a
rem  Chinese Windows). A UTF-8 Chinese .bat is mangled into
rem  garbage commands. All Chinese text lives in grab.py instead.
rem ============================================================
setlocal
cd /d "%~dp0"
title 12306 ticket grabber (console)

where python >nul 2>nul
if errorlevel 1 (
    echo.
    echo [X] Python not found in PATH.
    echo     Install Python 3.9+ from https://www.python.org/downloads/
    echo     and tick "Add python.exe to PATH" during install.
    echo.
    pause
    exit /b 1
)

python "%~dp0grab.py"
set RC=%errorlevel%

echo.
if %RC% neq 0 echo [X] exited with code %RC%, see messages above.
echo Press any key to close this window . . .
pause >nul
endlocal
exit /b %RC%
