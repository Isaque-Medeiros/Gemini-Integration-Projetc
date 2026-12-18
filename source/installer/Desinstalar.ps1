<#
.SYNOPSIS
    Desinstala o Climo.

.DESCRIPTION
    Para o watcher e o inbox, remove atalhos, a entrada de desinstalacao e os
    arquivos da aplicacao. Por padrao PRESERVA os dados (configuracao, fila,
    logs, projetos, perfil do Chrome); use -RemoverDados para apagar tudo.

    OBS.: ASCII de proposito (PowerShell 5.1 + .ps1 sem BOM).

.EXAMPLE
    .\Desinstalar.ps1                    # remove o programa, mantem dados
    .\Desinstalar.ps1 -RemoverDados      # remove tudo
#>
[CmdletBinding()]
param(
    [string]$Destino = "",
    [switch]$RemoverDados,
    [switch]$SemAtalhos,
    [switch]$SemRegistro
)

$ErrorActionPreference = "Continue"

function Escrever($texto) { Write-Host "  $texto" }

if (-not $Destino) {
    if ($env:LOCALAPPDATA) { $Destino = Join-Path $env:LOCALAPPDATA "Climo" }
    else { $Destino = Join-Path $env:USERPROFILE "Climo" }
}

Write-Host ""
Write-Host "  Climo - desinstalacao" -ForegroundColor Cyan
Write-Host "  pasta: $Destino"
Write-Host ""

# --- 1) encerra os servicos DESTA instalacao --------------------------------
# Cuidado: filtrar por nome do script (watcher.py) mataria o watcher de OUTRA
# instalacao. Identificamos os PIDs pelo heartbeat/lock desta pasta e por
# processos cujo executavel esta sob ela.
$pids = New-Object System.Collections.Generic.HashSet[int]

function RegistrarPid($valor) {
    if ($null -ne $valor) {
        $numero = 0
        if ([int]::TryParse([string]$valor, [ref]$numero) -and $numero -gt 0) {
            [void]$pids.Add($numero)
        }
    }
}

foreach ($arquivo in @("state\watcher_heartbeat.json", "state\watcher.lock")) {
    $caminho = Join-Path $Destino $arquivo
    if (-not (Test-Path $caminho)) { continue }
    $conteudo = Get-Content $caminho -Raw -ErrorAction SilentlyContinue
    if (-not $conteudo) { continue }
    if ($conteudo.TrimStart().StartsWith("{")) {
        try { RegistrarPid (ConvertFrom-Json $conteudo).pid } catch { }
    } else {
        $achado = [regex]::Match($conteudo, "pid=(\d+)")
        if ($achado.Success) { RegistrarPid $achado.Groups[1].Value }
    }
}

$todos = Get-CimInstance Win32_Process -Filter "Name = 'python.exe' or Name = 'pythonw.exe'" -ErrorAction SilentlyContinue
foreach ($processo in $todos) {
    if ($processo.ExecutablePath -and $processo.ExecutablePath.ToLower().StartsWith($Destino.ToLower())) {
        RegistrarPid $processo.ProcessId
    }
}

# Inclui filhos (o launcher do venv cria o interpretador base como filho).
$expandir = $true
while ($expandir) {
    $expandir = $false
    foreach ($processo in $todos) {
        if ($pids.Contains([int]$processo.ParentProcessId) -and -not $pids.Contains([int]$processo.ProcessId)) {
            [void]$pids.Add([int]$processo.ProcessId)
            $expandir = $true
        }
    }
}

$parados = 0
# NAO usar $pid como variavel de laco: e automatica (read-only) no PowerShell.
foreach ($idProcesso in $pids) {
    try {
        Stop-Process -Id $idProcesso -Force -ErrorAction Stop
        $parados++
    } catch {
        # processo ja nao existe: normal
    }
}
if ($parados -gt 0) { Escrever "$parados processo(s) desta instalacao encerrado(s)" }
else { Escrever "nenhum processo desta instalacao em execucao" }

Start-Sleep -Milliseconds 800

# --- 2) atalhos -------------------------------------------------------------
if (-not $SemAtalhos) {
    $ws = New-Object -ComObject WScript.Shell
    foreach ($pasta in @([Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("Startup"))) {
        if (-not $pasta) { continue }
        $atalho = Join-Path $pasta "Climo.lnk"
        if (-not (Test-Path $atalho)) { continue }
        try {
            $alvo = $ws.CreateShortcut($atalho).TargetPath
            if (-not $alvo -or $alvo.ToLower().StartsWith($Destino.ToLower())) {
                Remove-Item $atalho -Force
                Escrever "atalho removido de $pasta"
            }
        } catch {
            Write-Host "  [aviso] nao consegui ler o atalho $atalho" -ForegroundColor Yellow
        }
    }
}

# --- 3) entrada de desinstalacao -------------------------------------------
if (-not $SemRegistro) {
    $chave = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Climo"
    if (Test-Path $chave) {
        Remove-Item $chave -Recurse -Force
        Escrever "entrada de desinstalacao removida"
    }
}

# --- 4) arquivos da aplicacao ----------------------------------------------
$arquivos = @(
    "Climo.exe", "AutoAgent.bat", "cli.py", "watcher.py", "inbox_server.py",
    "control_server.py", "desktop_app.py",
    "requirements.txt", "pyproject.toml", "README.md",
    "models_config.py", "skills_rapidas.py", ".env.example"
)
$pastas = @("autoagent", "exemplos", "docs", "installer", "control-ui", "msix")

foreach ($arquivo in $arquivos) {
    $caminho = Join-Path $Destino $arquivo
    if (Test-Path $caminho) { Remove-Item $caminho -Force -ErrorAction SilentlyContinue }
}
foreach ($pasta in $pastas) {
    $caminho = Join-Path $Destino $pasta
    if (Test-Path $caminho) { Remove-Item $caminho -Recurse -Force -ErrorAction SilentlyContinue }
}
Escrever "arquivos da aplicacao removidos"

# --- 5) dados ---------------------------------------------------------------
$dados = @("venv", "logs", "state", "queue", "projects", "ChromeProfile", ".env")
if ($RemoverDados) {
    foreach ($item in $dados) {
        $caminho = Join-Path $Destino $item
        if (Test-Path $caminho) { Remove-Item $caminho -Recurse -Force -ErrorAction SilentlyContinue }
    }
    Escrever "dados removidos"
    if ((Test-Path $Destino) -and -not (Get-ChildItem $Destino -Force | Select-Object -First 1)) {
        Remove-Item $Destino -Recurse -Force -ErrorAction SilentlyContinue
    }
} else {
    Escrever "dados preservados em $Destino (use -RemoverDados para apagar)"
}

Write-Host ""
Write-Host "  Desinstalacao concluida." -ForegroundColor Green
Write-Host ""
exit 0
