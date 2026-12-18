<#
.SYNOPSIS
    Instala o Climo em %LOCALAPPDATA%\Climo.

.DESCRIPTION
    Instalador leve, sem privilegio de administrador e sem dependencias externas.
    Copia a aplicacao, preserva configuracao/dados em atualizacoes, cria os
    atalhos (Area de Trabalho e Inicializar) e registra a entrada de
    desinstalacao em "Aplicativos e recursos" do usuario.

    O ambiente Python (venv + dependencias) e criado no primeiro uso pelo
    AutoAgent.bat (identificador interno) -- no instalador, para ele nao ficar
    5 minutos "parado".

    OBS.: este arquivo e ASCII de proposito. O PowerShell 5.1 le .ps1 sem BOM
    como ANSI e acentos quebrariam a execucao.

.EXAMPLE
    .\Instalar.ps1
    .\Instalar.ps1 -Destino D:\AutoAgent -Iniciar

.EXAMPLE
    # Teste sem tocar em atalhos nem no registro:
    .\Instalar.ps1 -Destino C:\Temp\AutoAgent -SemAtalhos -SemRegistro
#>
[CmdletBinding()]
param(
    [string]$Destino = "",
    [string]$Origem = "",
    [switch]$SemAtalhos,
    [switch]$SemRegistro,
    [switch]$Iniciar
)

$ErrorActionPreference = "Stop"

function Escrever($texto) { Write-Host "  $texto" }
function Falhar($texto) { Write-Host "  [ERRO] $texto" -ForegroundColor Red; exit 1 }

# --- caminhos ---------------------------------------------------------------
if (-not $Origem) { $Origem = Split-Path -Parent $PSScriptRoot }
if (-not $Destino) {
    if ($env:LOCALAPPDATA) { $Destino = Join-Path $env:LOCALAPPDATA "Climo" }
    else { $Destino = Join-Path $env:USERPROFILE "Climo" }
}
$Origem = (Resolve-Path $Origem).Path

Write-Host ""
Write-Host "  Climo - instalacao" -ForegroundColor Cyan
Write-Host "  origem:  $Origem"
Write-Host "  destino: $Destino"
Write-Host ""

if (-not (Test-Path (Join-Path $Origem "autoagent\config.py"))) {
    Falhar "pacote incompleto: nao encontrei autoagent\config.py em $Origem"
}

# Encerra instancias anteriores em execucao dentro de $Destino antes de atualizar arquivos
if (Test-Path $Destino) {
    try {
        $procs = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
            ($_.ExecutablePath -and $_.ExecutablePath.StartsWith($Destino, [System.StringComparison]::OrdinalIgnoreCase)) -or
            ($_.CommandLine -and $_.CommandLine.IndexOf($Destino, [System.StringComparison]::OrdinalIgnoreCase) -ge 0 -and $_.Name -match "^(python|pythonw|climo-engine)")
        }
        foreach ($pr in $procs) {
            if ($pr.ProcessId -and $pr.ProcessId -ne $PID) {
                Stop-Process -Id $pr.ProcessId -Force -ErrorAction SilentlyContinue
            }
        }
        Start-Sleep -Milliseconds 350
    } catch { }
}

# --- copia da aplicacao -----------------------------------------------------
$arquivos = @(
    "Climo.exe", "AutoAgent.bat", "cli.py", "watcher.py", "inbox_server.py",
    "control_server.py", "desktop_app.py",
    "requirements.txt", "pyproject.toml", "README.md",
    "models_config.py", "skills_rapidas.py", ".env.example"
)
$pastas = @("autoagent", "exemplos", "docs", "installer")

if (-not (Test-Path $Destino)) { New-Item -ItemType Directory -Path $Destino -Force | Out-Null }

foreach ($arquivo in $arquivos) {
    $origemArquivo = Join-Path $Origem $arquivo
    if (Test-Path $origemArquivo) {
        Copy-Item $origemArquivo -Destination $Destino -Force
    }
}
foreach ($pasta in $pastas) {
    $origemPasta = Join-Path $Origem $pasta
    if (Test-Path $origemPasta) {
        Copy-Item $origemPasta -Destination $Destino -Recurse -Force
    }
}
$uiDistOrigem = Join-Path $Origem "control-ui\dist"
if (Test-Path $uiDistOrigem) {
    $uiDistDestino = Join-Path $Destino "control-ui\dist"
    if (-not (Test-Path $uiDistDestino)) { New-Item -ItemType Directory -Path $uiDistDestino -Force | Out-Null }
    Copy-Item (Join-Path $uiDistOrigem "*") -Destination $uiDistDestino -Recurse -Force
}
$msixAssetsOrigem = Join-Path $Origem "msix\Assets"
if (Test-Path $msixAssetsOrigem) {
    $msixAssetsDestino = Join-Path $Destino "msix\Assets"
    if (-not (Test-Path $msixAssetsDestino)) { New-Item -ItemType Directory -Path $msixAssetsDestino -Force | Out-Null }
    Copy-Item (Join-Path $msixAssetsOrigem "*") -Destination $msixAssetsDestino -Recurse -Force
}
Escrever "arquivos copiados"

# Limpa cache do Python que o Copy-Item trouxe junto.
Get-ChildItem -Path $Destino -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue |
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue

# --- pastas de execucao -----------------------------------------------------
foreach ($pasta in @("logs", "state", "queue", "queue\Concluidos", "queue\Falhas", "queue\Processando", "queue\Relatorios", "projects", "ChromeProfile")) {
    $caminho = Join-Path $Destino $pasta
    if (-not (Test-Path $caminho)) { New-Item -ItemType Directory -Path $caminho -Force | Out-Null }
}

# --- configuracao -----------------------------------------------------------
$envDestino = Join-Path $Destino ".env"
$envExemplo = Join-Path $Destino ".env.example"
if ((Test-Path $envExemplo) -and -not (Test-Path $envDestino)) {
    Copy-Item $envExemplo -Destination $envDestino -Force
    Escrever "configuracao criada (.env) - edite DEEPSEEK_API_KEY"
} elseif (Test-Path $envDestino) {
    Escrever "configuracao existente preservada (.env)"
}

# Le a versao do pacote instalado.
$versao = "0.0.0"
$init = Join-Path $Destino "autoagent\__init__.py"
if (Test-Path $init) {
    $linha = Select-String -Path $init -Pattern '__version__\s*=\s*"([0-9.]+)"' | Select-Object -First 1
    if ($linha -and $linha.Matches.Count -gt 0) { $versao = $linha.Matches[0].Groups[1].Value }
}

$bat = Join-Path $Destino "AutoAgent.bat"
$exeGui = Join-Path $Destino "Climo.exe"
$alvoAtalho = if (Test-Path $exeGui) { $exeGui } else { $bat }
$iconeArquivo = Join-Path $Destino "installer\Climo.ico"
if (Test-Path $iconeArquivo) {
    $icone = "$iconeArquivo,0"
} else {
    $icone = "$env:SystemRoot\System32\SHELL32.dll,21"
}

$fornecedor = "Isaque de Medeiros Pinto"
$cnpj = "69.410.752/0001-27"
$site = "https://isaque-medeiros.github.io/Gemini-Integration-Projetc/"
$github = "https://github.com/Isaque-Medeiros/Gemini-Integration-Projetc"
$contato = "medeirosisaque765@gmail.com"

# --- atalhos ----------------------------------------------------------------
if (-not $SemAtalhos) {
    $ws = New-Object -ComObject WScript.Shell

    $desktop = [Environment]::GetFolderPath("Desktop")
    if ($desktop) {
        $atalho = $ws.CreateShortcut((Join-Path $desktop "Climo.lnk"))
        $atalho.TargetPath = $alvoAtalho
        $atalho.WorkingDirectory = $Destino
        $atalho.IconLocation = $icone
        $atalho.Description = "Climo - abre a interface grafica do assistente"
        $atalho.Save()
        Escrever "atalho Climo na Area de Trabalho"
    }

    $pastaStartup = [Environment]::GetFolderPath("Startup")
    if ($pastaStartup) {
        $atalhoAuto = $ws.CreateShortcut((Join-Path $pastaStartup "Climo.lnk"))
        $atalhoAuto.TargetPath = $alvoAtalho
        $atalhoAuto.Arguments = "/silent"
        $atalhoAuto.WorkingDirectory = $Destino
        $atalhoAuto.WindowStyle = 7
        $atalhoAuto.IconLocation = $icone
        $atalhoAuto.Description = "Climo (inicializacao automatica)"
        $atalhoAuto.Save()
        Escrever "atalho Climo em Inicializar (roda no logon)"
    }
}

# --- entrada de desinstalacao ----------------------------------------------
if (-not $SemRegistro) {
    $chave = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Climo"
    if (-not (Test-Path $chave)) { New-Item -Path $chave -Force | Out-Null }

    $desinstalador = Join-Path $Destino "installer\Desinstalar.ps1"
    $comando = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$desinstalador`" -Destino `"$Destino`""

    $tamanhoKb = [int][Math]::Ceiling((Get-ChildItem $Destino -Recurse -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum / 1KB)

    Set-ItemProperty -Path $chave -Name "DisplayName" -Value "Climo (Auto Agent)"
    Set-ItemProperty -Path $chave -Name "DisplayVersion" -Value $versao
    Set-ItemProperty -Path $chave -Name "DisplayIcon" -Value $icone
    Set-ItemProperty -Path $chave -Name "Publisher" -Value $fornecedor
    Set-ItemProperty -Path $chave -Name "URLInfoAbout" -Value $site
    Set-ItemProperty -Path $chave -Name "URLUpdateInfo" -Value $github
    Set-ItemProperty -Path $chave -Name "HelpLink" -Value "$github/issues"
    Set-ItemProperty -Path $chave -Name "Contact" -Value $contato
    Set-ItemProperty -Path $chave -Name "Comments" -Value "Fornecedor: $fornecedor - CNPJ $cnpj"
    Set-ItemProperty -Path $chave -Name "InstallLocation" -Value $Destino
    Set-ItemProperty -Path $chave -Name "InstallDate" -Value (Get-Date -Format "yyyyMMdd")
    if ($tamanhoKb -gt 0) {
        Set-ItemProperty -Path $chave -Name "EstimatedSize" -Value $tamanhoKb -Type DWord
    }
    Set-ItemProperty -Path $chave -Name "UninstallString" -Value $comando
    Set-ItemProperty -Path $chave -Name "QuietUninstallString" -Value $comando
    Set-ItemProperty -Path $chave -Name "NoModify" -Value 1 -Type DWord
    Set-ItemProperty -Path $chave -Name "NoRepair" -Value 1 -Type DWord
    Escrever "entrada em Aplicativos e recursos (versao $versao)"
}

# --- resultado --------------------------------------------------------------
$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) {
    Write-Host ""
    Write-Host "  [AVISO] Python nao esta no PATH." -ForegroundColor Yellow
    Write-Host "          Instale Python 3.11+ marcando 'Add Python to PATH'."
}

Write-Host ""
Write-Host "  Instalado em: $Destino" -ForegroundColor Green
Write-Host ""
Write-Host "  Proximos passos:"
Write-Host "    1. edite $envDestino  (DEEPSEEK_API_KEY)"
Write-Host "    2. abra o atalho Climo na Area de Trabalho"
Write-Host "       (ou rode: `"$bat`")"
Write-Host ""

if ($Iniciar) {
    Escrever "iniciando o Climo..."
    Start-Process -FilePath $alvoAtalho -WorkingDirectory $Destino | Out-Null
}

exit 0
