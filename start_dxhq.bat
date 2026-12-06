@echo off
rem DX-HQ one-click launcher for Windows. Double-click it (or run "start_dxhq.bat --demo" for the demo station).
title DX-HQ
cd /d "%~dp0"
set PY=
rem prefer the Python launcher, then python on PATH - but only a real Python 3.10+ (not the Microsoft Store stub)
where py >nul 2>nul && py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul && set PY=py -3
if "%PY%"=="" (
  where python >nul 2>nul && python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul && set PY=python
)
if "%PY%"=="" goto nopython
%PY% launcher.py %*
if errorlevel 1 pause
exit /b

:nopython
echo.
echo  DX-HQ needs Python 3.10 or newer, and it was not found on this PC.
echo.
where winget >nul 2>nul
if errorlevel 1 goto manual
choice /c YN /m " Install Python 3.12 now with winget (Microsoft's package manager)"
if errorlevel 2 goto manual
winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements
echo.
echo  Python installed. Close this window and double-click start_dxhq.bat again
echo  (a fresh window is needed so Windows picks up the new PATH).
pause
exit /b 1

:manual
echo  Download it from https://www.python.org/downloads/  and tick "Add python.exe to PATH" in the installer.
echo  Then double-click start_dxhq.bat again.
start "" https://www.python.org/downloads/
pause
exit /b 1
