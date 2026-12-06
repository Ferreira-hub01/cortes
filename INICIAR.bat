@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
 echo Execute INSTALAR.bat primeiro.
 pause
 exit /b 1
)
.venv\Scripts\python.exe updater.py
if errorlevel 1 exit /b 1
.venv\Scripts\python.exe app.py
pause
