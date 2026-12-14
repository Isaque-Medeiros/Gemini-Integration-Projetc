<#
.SYNOPSIS
    Assina o instalador Climo com um certificado de assinatura de codigo (PFX).

.DESCRIPTION
    Usa o signtool.exe do Windows SDK para aplicar Authenticode com timestamp.
    Este script NAO gera o certificado; ele apenas assina com um PFX ja existente.

.EXAMPLE
    .\tools\sign-installer.ps1 -PfxPath ".\certificado.pfx" -Password "SuaSenha"
    .\tools\sign-installer.ps1 -FilePath ".\downloads\Climo-Setup-3.2.0.exe" -PfxPath ".\certificado.pfx" -Password "SuaSenha"
#>
[CmdletBinding()]
param(
    [string]$FilePath = (Join-Path $PSScriptRoot '..\downloads\Climo-Setup-3.2.0.exe'),
    [Parameter(Mandatory = $true)]
    [string]$PfxPath,
    [Parameter(Mandatory = $true)]
    [string]$Password,
    [string]$TimestampServer = 'http://timestamp.digicert.com'
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$FilePath = (Resolve-Path $FilePath).Path

function Find-Signtool {
    $cmd = Get-Command signtool.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }

    $kits = @(
        "${env:ProgramFiles(x86)}\Windows Kits\10\bin\10.0.*\x64\signtool.exe",
        "${env:ProgramFiles(x86)}\Windows Kits\10\bin\10.0.*\x86\signtool.exe",
        "$env:ProgramFiles\Windows Kits\10\bin\10.0.*\x64\signtool.exe"
    )
    foreach ($pattern in $kits) {
        $found = Get-Item -Path $pattern -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($found) { return $found.FullName }
    }
    return $null
}

$signtool = Find-Signtool
if (-not $signtool) {
    throw 'signtool.exe nao encontrado. Instale o Windows SDK (componente "Signing Tools for Desktop Apps") ou adicione ao PATH.'
}

if (-not (Test-Path -LiteralPath $PfxPath)) {
    throw "PFX nao encontrado: $PfxPath"
}

Write-Host "Assinando: $FilePath" -ForegroundColor Cyan
Write-Host "Certificado: $PfxPath"

& $signtool sign /fd SHA256 /tr $TimestampServer /td SHA256 /f $PfxPath /p $Password $FilePath
if ($LASTEXITCODE -ne 0) {
    throw "signtool falhou com codigo $LASTEXITCODE"
}

Write-Host ''
Write-Host 'Verificando assinatura...' -ForegroundColor Cyan
Get-AuthenticodeSignature -LiteralPath $FilePath | Format-List Status, StatusMessage, SignerCertificate

Write-Host ''
Write-Host 'Assinatura concluida. Atualize os hashes no site e no README.' -ForegroundColor Green
