@echo off
chcp 65001 >nul
setlocal EnableExtensions
title Climo - Central do Assistente

cd /d "%~dp0"
set "RAIZ=%~dp0"
set "PY=%RAIZ%venv\Scripts\python.exe"
set "PYW=%RAIZ%venv\Scripts\pythonw.exe"
set "READY=%RAIZ%venv\.climo-ready-3.3.0"
set "LOG=%RAIZ%logs\boot.log"
set "SILENCIOSO="
set "APP_ARGS="
if /i "%~1"=="/silent" (
    set "SILENCIOSO=1"
    set "APP_ARGS=--headless"
)

if not exist "%RAIZ%logs" mkdir "%RAIZ%logs" >nul 2>&1

if exist "%READY%" if exist "%PY%" (
    "%PY%" -c "import PIL, pystray, dotenv, requests, psutil, fastapi, uvicorn, httpx, desktop_app" >nul 2>&1
    if not errorlevel 1 goto :ambiente_ok
)

echo.
echo   ============================================================
echo    Climo 3.3.0 - Preparando ambiente na primeira execucao...
echo    Aguarde alguns instantes; a Central Web abrira sozinha.
echo   ============================================================
echo.

set "PYTHON_EXE="
set "PYTHON_ARGS="
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if not errorlevel 1 set "PYTHON_EXE=python"
if not defined PYTHON_EXE (
    py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
    if not errorlevel 1 (
        set "PYTHON_EXE=py"
        set "PYTHON_ARGS=-3"
    )
)
if not defined PYTHON_EXE (
    for %%V in (313 312 311 314) do (
        if exist "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe" (
            "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe" -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
            if not errorlevel 1 if not defined PYTHON_EXE set "PYTHON_EXE=%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe"
        )
        if exist "%ProgramFiles%\Python%%V\python.exe" (
            "%ProgramFiles%\Python%%V\python.exe" -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
            if not errorlevel 1 if not defined PYTHON_EXE set "PYTHON_EXE=%ProgramFiles%\Python%%V\python.exe"
        )
    )
)
if not defined PYTHON_EXE (
    echo   [ERRO] Python 3.11+ nao encontrado no PATH.
    echo          Instale o Python 3.11+ em https://www.python.org/downloads/
    echo          marque "Add Python to PATH" e abra o Climo novamente.
    echo [%date% %time%] ERRO: Python 3.11+ ausente>> "%LOG%"
    if not defined SILENCIOSO pause
    exit /b 1
)

if not exist "%PY%" (
    echo   [1/3] Criando ambiente isolado (venv)...
    "%PYTHON_EXE%" %PYTHON_ARGS% -m venv "%RAIZ%venv" >> "%LOG%" 2>&1
    if errorlevel 1 (
        echo   [ERRO] Falha ao criar venv. Veja logs\boot.log
        if not defined SILENCIOSO pause
        exit /b 1
    )
)

echo   [2/3] Instalando dependencias da Central Web e automacao...
"%PY%" -m pip install --upgrade pip >> "%LOG%" 2>&1
"%PY%" -m pip install -r "%RAIZ%requirements.txt" >> "%LOG%" 2>&1
if errorlevel 1 (
    echo   [ERRO] Falha ao instalar dependencias Python. Veja logs\boot.log
    if not defined SILENCIOSO pause
    exit /b 1
)
"%PY%" -m pip install --no-deps rapidocr-onnxruntime >> "%LOG%" 2>&1
"%PY%" -m pip install onnxruntime pyclipper shapely pyyaml six >> "%LOG%" 2>&1

echo   [3/3] Preparando navegador integrado (Chromium)...
"%PY%" -m playwright install chromium >> "%LOG%" 2>&1
if errorlevel 1 echo [%date% %time%] AVISO: playwright install chromium falhou>> "%LOG%"

type nul > "%READY%"
echo [%date% %time%] Ambiente preparado com sucesso>> "%LOG%"

:ambiente_ok
if not exist "%RAIZ%.env" if exist "%RAIZ%.env.example" copy /y "%RAIZ%.env.example" "%RAIZ%.env" >nul 2>&1

if exist "%RAIZ%climo-engine\climo-engine.exe" (
    echo [%date% %time%] Iniciando climo-engine.exe %APP_ARGS%>> "%LOG%"
    start "Climo" "%RAIZ%climo-engine\climo-engine.exe" %APP_ARGS%
    exit /b 0
)

if not exist "%RAIZ%desktop_app.py" goto :sem_desktop_app

"%PY%" -c "import desktop_app" >> "%LOG%" 2>&1
if errorlevel 1 (
    echo   [ERRO] Falha ao validar desktop_app.py. Veja logs\boot.log
    echo [%date% %time%] ERRO: import desktop_app falhou>> "%LOG%"
    if not defined SILENCIOSO (
        type "%LOG%"
        pause
    )
    exit /b 1
)

set "RUNNER=%PYW%"
if not exist "%RUNNER%" set "RUNNER=%PY%"
echo [%date% %time%] Iniciando desktop_app.py com %RUNNER% %APP_ARGS%>> "%LOG%"
start "Climo" "%RUNNER%" "%RAIZ%desktop_app.py" %APP_ARGS%
if errorlevel 1 (
    echo   [ERRO] Nao foi possivel iniciar %RUNNER%. Veja logs\boot.log
    echo [%date% %time%] ERRO: start desktop_app.py falhou>> "%LOG%"
    if not defined SILENCIOSO pause
    exit /b 1
)
exit /b 0

:sem_desktop_app
echo [%date% %time%] ERRO: desktop_app.py nao encontrado>> "%LOG%"
if not defined SILENCIOSO (
    echo   [ERRO] desktop_app.py nao encontrado em %RAIZ%
    pause
)
exit /b 1
