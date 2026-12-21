<#
.SYNOPSIS
    Pipeline automatizado de empacotamento MSIX + assinatura + WACK para Microsoft Store (Fase 7).
.DESCRIPTION
    Executa em Windows:
      1. Build da Central Web (source/control-ui/dist)
      2. Geração dos assets visuais Store (source/msix/Assets)
      3. Freeze autocontido PyInstaller --onedir (climo-engine.exe)
      4. Montagem do pacote MSIX via makeappx.exe
      5. Assinatura via PFX ou Azure Trusted Signing
      6. Validação opcional com Windows App Certification Kit (appcert.exe)
#>
[CmdletBinding()]
param(
    [string]$Version = "3.3.0.0",
    [string]$Publisher = "CN=694B8508-1DD3-44CF-A98D-EF63977CD04A",
    [string]$PfxPath = $env:MSIX_PFX_PATH,
    [string]$PfxPassword = $env:MSIX_PFX_PASSWORD,
    [string]$TimestampUrl = "http://timestamp.digicert.com",
    [switch]$RunWack
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path "$PSScriptRoot\..\..").Path
$SourceDir = Join-Path $RepoRoot "source"
$ControlUiDir = Join-Path $SourceDir "control-ui"
$StageDir = Join-Path $SourceDir "dist\msix_stage"
$OutMsix = Join-Path $SourceDir "dist\Climo-$Version-x64.msix"

Write-Host "==> 1/5 Compilando Control UI..." -ForegroundColor Cyan
Push-Location $ControlUiDir
try {
    if (-not (Test-Path "node_modules")) { npm ci }
    npm run build
} finally {
    Pop-Location
}

Write-Host "==> 2/5 Gerando assets visuais MSIX..." -ForegroundColor Cyan
python (Join-Path $PSScriptRoot "generate_assets.py")

Write-Host "==> 3/5 Congelando backend autocontido (PyInstaller --onedir)..." -ForegroundColor Cyan
Push-Location $SourceDir
try {
    pyinstaller --noconfirm --clean (Join-Path $SourceDir "installer\climo_engine.spec")
} finally {
    Pop-Location
}

$EngineDist = Join-Path $SourceDir "dist\climo-engine"
if (-not (Test-Path (Join-Path $EngineDist "climo-engine.exe"))) {
    throw "climo-engine.exe não encontrado após freeze do PyInstaller."
}

Write-Host "==> 4/5 Preparando staging e empacotando MSIX..." -ForegroundColor Cyan
if (Test-Path $StageDir) { Remove-Item $StageDir -Recurse -Force }
New-Item -ItemType Directory -Path $StageDir -Force | Out-Null
Copy-Item $EngineDist (Join-Path $StageDir "climo-engine") -Recurse -Force
Copy-Item (Join-Path $PSScriptRoot "Assets") (Join-Path $StageDir "Assets") -Recurse -Force

# Remove diretório não utilizado do python-docx que contém [Content_Types].xml (nome reservado OPC que quebra o makeappx.exe)
$UnusedDocxTemplate = Join-Path $StageDir "climo-engine\_internal\docx\templates\default-docx-template"
if (Test-Path $UnusedDocxTemplate) {
    Remove-Item $UnusedDocxTemplate -Recurse -Force
}

$ManifestRaw = Get-Content (Join-Path $PSScriptRoot "AppxManifest.xml") -Raw -Encoding UTF8
$ManifestRaw = $ManifestRaw -creplace '(\s)Version="[^"]+"', "`$1Version=`"$Version`""
$ManifestRaw = $ManifestRaw -creplace '(\s)Publisher="[^"]+"', "`$1Publisher=`"$Publisher`""
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText((Join-Path $StageDir "AppxManifest.xml"), $ManifestRaw, $Utf8NoBom)

$WinKits = Get-ChildItem "C:\Program Files (x86)\Windows Kits\10\bin" -Directory -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -match '^\d+\.\d+' } | Sort-Object Name -Descending | Select-Object -First 1
$MakeAppx = if ($WinKits) { Join-Path $WinKits.FullName "x64\makeappx.exe" } else { "makeappx.exe" }
$SignTool = if ($WinKits) { Join-Path $WinKits.FullName "x64\signtool.exe" } else { "signtool.exe" }

if (Test-Path $OutMsix) { Remove-Item $OutMsix -Force }
& $MakeAppx pack /d $StageDir /p $OutMsix /o
if ($LASTEXITCODE -ne 0) { throw "makeappx.exe falhou com código $LASTEXITCODE." }

Write-Host "==> 5/5 Assinatura digital..." -ForegroundColor Cyan
if ($PfxPath -and (Test-Path $PfxPath)) {
    $signArgs = @("sign", "/fd", "SHA256", "/f", $PfxPath, "/tr", $TimestampUrl, "/td", "SHA256")
    if ($PfxPassword) { $signArgs += @("/p", $PfxPassword) }
    $signArgs += $OutMsix
    & $SignTool @signArgs
    if ($LASTEXITCODE -ne 0) { throw "signtool.exe falhou." }
} else {
    Write-Warning "MSIX_PFX_PATH não informado. Configure Azure Trusted Signing ou PFX antes de distribuir fora da Store."
}

if ($RunWack) {
    $AppCert = "C:\Program Files (x86)\Windows Kits\10\App Certification Kit\appcert.exe"
    if (Test-Path $AppCert) {
        $WackReport = Join-Path $SourceDir "dist\wack-report.xml"
        & $AppCert reset
        & $AppCert test -appxpackagepath $OutMsix -reportoutputpath $WackReport
        Write-Host "Relatório WACK salvo em: $WackReport" -ForegroundColor Green
    } else {
        Write-Warning "Windows App Certification Kit (appcert.exe) não encontrado."
    }
}

Write-Host "MSIX gerado com sucesso em: $OutMsix" -ForegroundColor Green
