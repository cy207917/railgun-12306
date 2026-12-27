@echo off
rem ============================================================
rem  12306 grabber launcher (GUI)
rem  IMPORTANT: keep this file pure ASCII.
rem  cmd.exe reads .bat bytes as the console codepage (cp936 on a
rem  Chinese Windows). A UTF-8 Chinese .bat is mangled into
rem  garbage commands. All Chinese text lives in gui.py instead.
rem ============================================================
setlocal
cd /d "%~dp0"
title 12306 ticket grabber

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

rem pythonw = no console window. Fall back to python if it is missing.
where pythonw >nul 2>nul
if errorlevel 1 (
    python "%~dp0gui.py"
) else (
    start "" pythonw "%~dp0gui.py"
)
endlocal
exit /b 0
