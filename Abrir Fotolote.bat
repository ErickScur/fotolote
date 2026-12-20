@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" -m fotolote.launcher
    exit /b 0
)
echo O Fotolote ainda nao foi preparado neste computador.
echo Peca a quem instalou o programa para preparar o ambiente e tente de novo.
pause
