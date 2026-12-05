@echo off
chcp 65001 >nul
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup\installer.ps1"
if errorlevel 1 echo. & echo Une erreur est survenue pendant l'installation.
echo.
pause
