<#
.SYNOPSIS
    Cria um certificado de assinatura de codigo AUTOASSINADO para TESTE LOCAL.

.DESCRIPTION
    ATENCAO: este certificado NAO e confiavel em outros computadores.
    Ele serve apenas para validar o fluxo de assinatura em desenvolvimento.

.EXAMPLE
    .\tools\create-self-signed-test-cert.ps1
#>
[CmdletBinding()]
param(
    [string]$Subject = 'CN=Isaque de Medeiros Pinto',
    [string]$Password = 'ClimoTeste123!',
    [string]$OutDir = (Join-Path $PSScriptRoot '_cert')
)

$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

$cert = New-SelfSignedCertificate -Type CodeSigningCert `
    -Subject $Subject `
    -CertStoreLocation 'Cert:\CurrentUser\My' `
    -KeyExportPolicy Exportable `
    -NotAfter (Get-Date).AddYears(2)

$secure = ConvertTo-SecureString -String $Password -Force -AsPlainText
$pfxPath = Join-Path $OutDir 'Climo-Test.pfx'
Export-PfxCertificate -Cert $cert -FilePath $pfxPath -Password $secure | Out-Null

Write-Host "Certificado de teste criado: $pfxPath" -ForegroundColor Green
Write-Host "Thumbprint: $($cert.Thumbprint)"
Write-Host 'Para assinar (somente teste local):'
Write-Host "  tools\sign-installer.ps1 -PfxPath `"$pfxPath`" -Password `"$Password`""
Write-Host ''
Write-Host 'LEMBRETE: este certificado NAO remove o "Fornecedor Desconhecido" em outras maquinas.' -ForegroundColor Yellow
