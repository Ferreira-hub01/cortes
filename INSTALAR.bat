@echo off
setlocal
cd /d "%~dp0"
py -3.11 --version >nul 2>&1
if errorlevel 1 (
 echo Instale Python 3.11 em https://www.python.org/downloads/windows/ e execute novamente.
 pause
 exit /b 1
)
py -3.11 -m venv .venv
if errorlevel 1 goto erro
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto erro
where ffmpeg >nul 2>&1
if errorlevel 1 (
 echo FFmpeg nao encontrado. Instale com: winget install --id Gyan.FFmpeg -e
 echo Depois reabra este arquivo.
 pause
 exit /b 1
)
where ffprobe >nul 2>&1
if errorlevel 1 goto erro
echo Instalacao concluida. Abra INICIAR.bat.
pause
exit /b 0
:erro
echo Instalacao incompleta. Confira a mensagem acima.
pause
exit /b 1
