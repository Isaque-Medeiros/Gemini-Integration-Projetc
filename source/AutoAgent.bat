@echo off
REM ===========================================================================
REM  AutoAgent - ponto de entrada UNICO do sistema
REM
REM  Uso:
REM    AutoAgent.bat            -> instala (se preciso) e inicia tudo
REM    AutoAgent.bat /silent    -> idem, sem pausas (usado no boot do Windows)
REM
REM  O que ele faz, em ordem:
REM    1. cria o ambiente virtual e instala as dependencias, se faltarem;
REM    2. verifica se o watcher JA esta rodando (nao duplica instancia);
REM    3. espera a pasta da fila (Google Drive pode montar depois do logon);
REM    4. inicia o watcher da fila;
REM    5. inicia o inbox HTTP, se INBOX_ENABLED=true e a porta estiver livre;
REM    6. confirma que subiu e registra tudo em logs\boot.log.
REM ===========================================================================
chcp 65001 >nul
setlocal EnableExtensions
title AutoAgent

cd /d "%~dp0"
set "RAIZ=%~dp0"
set "PY=%RAIZ%venv\Scripts\python.exe"
set "LOG=%RAIZ%logs\boot.log"
set "SILENCIOSO="
if /i "%~1"=="/silent" set "SILENCIOSO=1"

if not exist "%RAIZ%logs" mkdir "%RAIZ%logs" >nul 2>&1
call :logar "===== boot iniciado ====="

REM ---------------------------------------------------------------------------
REM 1) Ambiente virtual / dependencias
REM ---------------------------------------------------------------------------
if not exist "%PY%" (
    echo.
    echo   [AutoAgent] Primeira execucao: instalando o ambiente...
    echo              Isso leva alguns minutos. Detalhes em logs\boot.log
    call :instalar
    if not exist "%PY%" (
        echo.
        echo   [ERRO] A instalacao falhou. Veja "%LOG%".
        call :logar "ERRO: instalacao falhou"
        if not defined SILENCIOSO pause
        exit /b 1
    )
)

REM ---------------------------------------------------------------------------
REM 2) Ja existe um watcher rodando?
REM ---------------------------------------------------------------------------
"%PY%" cli.py running >nul 2>&1
if not errorlevel 1 (
    call :logar "watcher ja estava em execucao"
    if not defined SILENCIOSO (
        echo.
        echo   [AutoAgent] O sistema JA ESTA em execucao. Nada a fazer.
        echo   Status: type "%RAIZ%state\watcher_heartbeat.json"
        echo.
        ping -n 7 127.0.0.1 >nul
    )
    exit /b 0
)

REM ---------------------------------------------------------------------------
REM 3) Espera a pasta da fila existir (Drive monta depois do logon)
REM ---------------------------------------------------------------------------
set "FILA="
for /f "usebackq tokens=1,* delims==" %%A in (`findstr /b /c:"QUEUE_DIR=" "%RAIZ%.env" 2^>nul`) do set "FILA=%%B"
if not defined FILA set "FILA=%RAIZ%queue"

if not exist "%FILA%" (
    call :logar "fila ausente no boot: %FILA% (aguardando)"
    if not defined SILENCIOSO echo   [AutoAgent] Aguardando a pasta da fila sincronizar...
    for /l %%i in (1,1,30) do (
        if exist "%FILA%" goto :fila_ok
        ping -n 3 127.0.0.1 >nul
    )
    call :logar "AVISO: fila ainda ausente; o watcher tentara por ate 5 min"
)
:fila_ok

REM ---------------------------------------------------------------------------
REM 4) Watcher da fila
REM ---------------------------------------------------------------------------
call :logar "iniciando watcher (fila=%FILA%)"
if not defined SILENCIOSO echo   [AutoAgent] Iniciando listener da fila: %FILA%
start "AutoAgent - Listener" /min "%PY%" watcher.py

REM ---------------------------------------------------------------------------
REM 5) Inbox HTTP (opcional)
REM ---------------------------------------------------------------------------
findstr /b /c:"INBOX_ENABLED=true" "%RAIZ%.env" >nul 2>&1
if not errorlevel 1 (
    netstat -ano 2>nul | findstr ":8787" | findstr "LISTENING" >nul 2>&1
    if errorlevel 1 (
        call :logar "iniciando inbox HTTP na porta 8787"
        if not defined SILENCIOSO echo   [AutoAgent] Iniciando inbox HTTP...
        start "AutoAgent - Inbox" /min "%PY%" inbox_server.py
    ) else (
        call :logar "inbox ja escutando na porta 8787"
    )
)

REM ---------------------------------------------------------------------------
REM 6) Confirmacao
REM ---------------------------------------------------------------------------
ping -n 6 127.0.0.1 >nul
"%PY%" cli.py running >nul 2>&1
if errorlevel 1 (
    call :logar "ATENCAO: watcher nao confirmou a inicializacao"
    echo.
    echo   [AVISO] O watcher nao confirmou. Veja "%RAIZ%logs\autoagent.log"
    if not defined SILENCIOSO pause
    exit /b 1
)

call :logar "watcher ativo e confirmado"
if not defined SILENCIOSO (
    echo.
    echo   ============================================================
    echo    AutoAgent em execucao.
    echo    Fila:     %FILA%
    echo    Heartbeat: state\watcher_heartbeat.json
    echo    Logs:      logs\autoagent.log
    echo    Parar:     feche a janela "AutoAgent - Listener"
    echo   ============================================================
    echo.
    ping -n 9 127.0.0.1 >nul
)
exit /b 0


REM ===========================================================================
REM Sub-rotinas
REM ===========================================================================
:instalar
    where python >nul 2>&1
    if errorlevel 1 (
        echo   [ERRO] Python nao encontrado no PATH.
        echo          Instale Python 3.11+ marcando "Add Python to PATH".
        call :logar "ERRO: python ausente do PATH"
        exit /b 1
    )
    call :logar "criando venv e instalando dependencias"
    python -m venv "%RAIZ%venv" >> "%LOG%" 2>&1
    "%PY%" -m pip install --upgrade pip >> "%LOG%" 2>&1
    "%PY%" -m pip install -r "%RAIZ%requirements.txt" >> "%LOG%" 2>&1
    "%PY%" -m pip install --no-deps rapidocr-onnxruntime >> "%LOG%" 2>&1
    "%PY%" -m pip install onnxruntime pyclipper shapely pyyaml six >> "%LOG%" 2>&1
    "%PY%" -m playwright install chromium >> "%LOG%" 2>&1
    if not exist "%RAIZ%.env" copy /y "%RAIZ%.env.example" "%RAIZ%.env" >nul 2>&1
    call :logar "instalacao concluida"
    exit /b 0

:logar
    echo [%date% %time%] %~1>> "%LOG%"
    exit /b 0
