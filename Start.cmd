@echo off
rem For developers: set up (first time) and run the app from this source folder.
rem To simply use the app, install it instead: see READ ME FIRST.txt
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start.ps1" %*
echo.
pause
