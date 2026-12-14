# Climo — Guia de Assinatura de Código

## 1. Por que o Windows mostra “Fornecedor Desconhecido”

O diálogo de segurança do Windows decide o **Fornecedor/Publisher** a partir da assinatura **Authenticode** do arquivo. Metadados como `CompanyName`, `ProductName` ou o CNPJ dentro do executável **não** são usados nesse diálogo.

- Arquivos `.exe`, `.dll` e `.msi` **podem** ser assinados.
- Arquivos `.bat` / `.cmd` **não podem** ser assinados; o Windows sempre mostra “Fornecedor Desconhecido” para eles. Por isso o ponto de entrada público do Climo é o instalador `.exe`.

## 2. O que resolve de verdade

Um certificado de assinatura de código emitido por uma **autoridade certificadora confiável** e reconhecida pelo Windows. Opções comuns:

| Opção | Observações |
|---|---|
| **Azure Trusted Signing** | Assinatura em nuvem, custo previsível, indicado para empresas com CNPJ; exige validação de identidade. |
| **Sectigo / DigiCert / SSL.com** | Certificados OV/EV comuns, validação da empresa. |
| **Certum** | Alternativa com preço acessível na Europa/global. |

Um certificado **EV** ajuda na reputação do SmartScreen mais rapidamente, mas **OV** também funciona.

> Não use certificado autoassinado para distribuir. Ele não é confiável em outros computadores e o aviso continua (ou piora). O certificado de teste local existe apenas para validar o fluxo de assinatura.

## 3. Assinar o instalador

Depois de obter o certificado (PFX ou HSM/assinatura em nuvem), assine com timestamp:

```powershell
signtool sign /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 `
  /f "certificado.pfx" /p "SENHA_DO_CERTIFICADO" `
  "downloads\Climo-Setup-3.3.0.exe"
```

Se usar certificado no cofre do Windows (em vez de PFX):

```powershell
signtool sign /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 `
  /sha1 "<THUMBPRINT>" "downloads\Climo-Setup-3.3.0.exe"
```

Verificar:

```powershell
Get-AuthenticodeSignature "downloads\Climo-Setup-3.3.0.exe" | Format-List Status, StatusMessage, SignerCertificate
```

Depois de assinar, recalcule o SHA-256 e atualize o site.

## 4. Reputação do SmartScreen

- Com certificado confiável, o campo Fornecedor passa a exibir **Isaque de Medeiros Pinto**.
- O SmartScreen ainda pode avisar nas primeiras execuções até acumular reputação (mais rápido com EV).
- Assinar sempre com timestamp evita que a assinatura “expire” quando o certificado vence.

## 5. Teste local (somente desenvolvimento)

Para testar o processo sem um certificado pago:

```powershell
tools\create-self-signed-test-cert.ps1
tools\sign-installer.ps1 -PfxPath "tools\_cert\Climo-Test.pfx" -Password "ClimoTeste123!"
```

Isso cria um certificado **de teste** e assina o instalador localmente. Ele **não é aceito em outros computadores** e serve apenas para conferir o fluxo.

## 6. Checklist de publicação

- [ ] Certificado OV/EV (ou Azure Trusted Signing) válido no nome/CNPJ do fornecedor.
- [ ] Assinatura aplicada com `signtool` + timestamp.
- [ ] `Get-AuthenticodeSignature` retorna `Valid`.
- [ ] Hashes e tamanhos atualizados em `index.html` e `README.md`.
