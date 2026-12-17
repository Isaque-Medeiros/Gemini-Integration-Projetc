@echo off
chcp 65001 >nul
setlocal EnableExtensions
title Climo — Inicializador

cd /d "%~dp0"
set "RAIZ=%~dp0"
set "PY=%RAIZ%venv\Scripts\python.exe"

if not exist "%PY%" (
    echo.
    echo   [Climo] Criando ambiente virtual Python e instalando dependencias pela primeira vez...
    python -m venv "%RAIZ%venv"
    if errorlevel 1 py -3 -m venv "%RAIZ%venv"
    if not exist "%PY%" (
        echo.
        echo   [ERRO] Python 3.11+ nao foi encontrado no seu computador!
        echo          Instale o Python 3.11+ em python.org e marque "Add Python to PATH".
        pause
        exit /b 1
    )
    "%PY%" -m pip install --upgrade pip >nul 2>&1
    "%PY%" -m pip install -r "%RAIZ%requirements.txt" >nul 2>&1
    "%PY%" -m playwright install chromium >nul 2>&1
)

if not exist "%RAIZ%.env" copy /y "%RAIZ%.env.example" "%RAIZ%.env" >nul 2>&1

echo.
echo   [Climo] Iniciando a interface grafica e servidor local...
start "" "%PY%" desktop_app.py
exit /b 0
