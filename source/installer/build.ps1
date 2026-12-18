<#
.SYNOPSIS
    Monta o pacote distribuivel do Climo (pasta + ZIP) e, opcionalmente, o
    instalador .exe via Inno Setup.

.DESCRIPTION
    Sempre gera:
      dist\Climo-<versao>\        pacote pronto para copiar/rodar
      dist\Climo-<versao>.zip     mesmo conteudo compactado

    Com -Inno e o Inno Setup instalado (winget install JRSoftware.InnoSetup):
      dist\Climo-Setup-<versao>.exe

    A versao vem de autoagent\__init__.py (fonte unica).

.EXAMPLE
    .\build.ps1
    .\build.ps1 -Inno
#>
[CmdletBinding()]
param(
    [switch]$Inno
)

$ErrorActionPreference = "Stop"

function Escrever($texto) { Write-Host "  $texto" }

$raiz = Split-Path -Parent $PSScriptRoot

# --- versao (fonte unica) ---------------------------------------------------
$init = Join-Path $raiz "autoagent\__init__.py"
if (-not (Test-Path $init)) { Write-Host "  [ERRO] autoagent\__init__.py nao encontrado"; exit 1 }

$achado = Select-String -Path $init -Pattern '__version__\s*=\s*"([0-9]+\.[0-9]+\.[0-9]+)"' | Select-Object -First 1
if (-not $achado) { Write-Host "  [ERRO] nao consegui ler a versao"; exit 1 }
$versao = $achado.Matches[0].Groups[1].Value

Write-Host ""
Write-Host "  Climo - build $versao" -ForegroundColor Cyan
Write-Host ""

# --- limpeza e copia --------------------------------------------------------
$distBase = Join-Path $raiz "dist"
$dist = Join-Path $distBase "Climo-$versao"
if (Test-Path $dist) { Remove-Item $dist -Recurse -Force }
New-Item -ItemType Directory -Path $dist -Force | Out-Null

$arquivos = @(
    "AutoAgent.bat", "cli.py", "watcher.py", "inbox_server.py",
    "control_server.py", "desktop_app.py",
    "requirements.txt", "pyproject.toml", "README.md",
    "models_config.py", "skills_rapidas.py", ".env.example"
)
$pastas = @("autoagent", "exemplos", "docs", "installer", "msix")

foreach ($arquivo in $arquivos) {
    $origem = Join-Path $raiz $arquivo
    if (Test-Path $origem) { Copy-Item $origem -Destination $dist -Force }
    else { Write-Host "  [aviso] ausente: $arquivo" -ForegroundColor Yellow }
}
foreach ($pasta in $pastas) {
    $origem = Join-Path $raiz $pasta
    if (Test-Path $origem) { Copy-Item $origem -Destination $dist -Recurse -Force }
    else { Write-Host "  [aviso] ausente: $pasta" -ForegroundColor Yellow }
}
$uiDist = Join-Path $raiz "control-ui\dist"
if (Test-Path $uiDist) {
    $uiDest = Join-Path $dist "control-ui\dist"
    New-Item -ItemType Directory -Path $uiDest -Force | Out-Null
    Copy-Item (Join-Path $uiDist "*") -Destination $uiDest -Recurse -Force
} else {
    Write-Host "  [aviso] ausente: control-ui\dist" -ForegroundColor Yellow
}

Get-ChildItem -Path $dist -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue |
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue

# --- launcher GUI Climo.exe (sem janela preta CMD) --------------------------
$launcherCs = Join-Path $PSScriptRoot "ClimoLauncher.cs"
$cscExe = @(
    "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe",
    "C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $cscExe) {
    $cmdCsc = Get-Command csc.exe -ErrorAction SilentlyContinue
    if ($cmdCsc) { $cscExe = $cmdCsc.Source }
}
if ($cscExe -and (Test-Path $launcherCs)) {
    $climoExeOut = Join-Path $dist "Climo.exe"
    $cscArgs = @("/nologo", "/target:winexe", "/optimize+", "/out:$climoExeOut", "/r:System.Windows.Forms.dll")
    $icoPath = Join-Path $PSScriptRoot "Climo.ico"
    if (Test-Path $icoPath) { $cscArgs += "/win32icon:$icoPath" }
    $manifestPath = Join-Path $PSScriptRoot "launcher.manifest"
    if (Test-Path $manifestPath) { $cscArgs += "/win32manifest:$manifestPath" }
    $cscArgs += $launcherCs
    & $cscExe @cscArgs | Out-Null
    if ((Test-Path $climoExeOut) -and ($LASTEXITCODE -eq 0)) {
        Escrever "launcher GUI gerado: $climoExeOut"
    } else {
        Write-Host "  [aviso] nao foi possivel compilar Climo.exe" -ForegroundColor Yellow
    }
}

$totalMb = [math]::Round(((Get-ChildItem $dist -Recurse -File | Measure-Object Length -Sum).Sum / 1MB), 1)
Escrever "pacote montado: $dist ($totalMb MB)"

# --- zip --------------------------------------------------------------------
$zip = Join-Path $distBase "Climo-$versao.zip"
if (Test-Path $zip) { Remove-Item $zip -Force }
Compress-Archive -Path (Join-Path $dist "*") -DestinationPath $zip -CompressionLevel Optimal
$zipMb = [math]::Round(((Get-Item $zip).Length / 1MB), 1)
Escrever "zip gerado: $zip ($zipMb MB)"

# --- instalador (Inno Setup) ------------------------------------------------
$iscc = $null
$comando = Get-Command iscc -ErrorAction SilentlyContinue
if ($comando) { $iscc = $comando.Source }
if (-not $iscc) {
    foreach ($caminho in @(
        "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
        "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
    )) {
        if (Test-Path $caminho) { $iscc = $caminho; break }
    }
}

if ($Inno) {
    if ($iscc) {
        Escrever "compilando instalador com Inno Setup..."
        & $iscc "/DVERSAO=$versao" "/DORIGEM=$dist" (Join-Path $PSScriptRoot "AutoAgent.iss") | Out-Host
        if ($LASTEXITCODE -ne 0) {
            Write-Host "  [ERRO] Inno Setup falhou (codigo $LASTEXITCODE)" -ForegroundColor Red
            exit 1
        }
        Escrever "instalador: $distBase\Climo-Setup-$versao.exe"
    } else {
        Write-Host "  [aviso] Inno Setup nao encontrado." -ForegroundColor Yellow
        Write-Host "          winget install --id JRSoftware.InnoSetup"
        Write-Host "          (o ZIP ja esta pronto para uso)"
    }
}

Write-Host ""
Write-Host "  OK: pacote $versao pronto em $distBase" -ForegroundColor Green
Write-Host "  Instale com: $dist\installer\Instalar.ps1" -ForegroundColor Green
Write-Host ""
exit 0
