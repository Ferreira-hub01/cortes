@echo off
setlocal
cd /d "%~dp0"
echo Cortes Studio - modo de homologacao seguro
echo Extraia o piloto em uma pasta nova e feche o Studio anterior.
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" pilot_launcher.py
) else (
  py -3.11 pilot_launcher.py
)
if errorlevel 1 echo Nao foi possivel abrir. Confira a mensagem acima.
pause
