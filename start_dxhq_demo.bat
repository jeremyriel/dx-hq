@echo off
rem Opens the DX-HQ demo station (UIC, Chicago - synthetic logs). Your own data is not touched.
cd /d "%~dp0"
call start_dxhq.bat --demo
