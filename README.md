# AutoAgent

**Seu PC executa o que você descreve.**

Site oficial e downloads: **https://isaque-medeiros.github.io/Gemini-Integration-Projetc/**

[![AutoAgent — Seu PC executa o que você descreve](assets/og-image.png)](https://isaque-medeiros.github.io/Gemini-Integration-Projetc/)

O AutoAgent é um agente autônomo para Windows que transforma ordens em linguagem natural em ações reais: navegador, controle visual de aplicativos, PowerShell, arquivos, captura de tela e relatórios com evidências.

## Download

| Artefato | Tamanho | SHA-256 |
|---|---|---|
| [Instalador para Windows](downloads/AutoAgent-Setup-3.1.0.exe) | 448 KB | `8639eea0778bfaf924f644d0dedb023019f0c995fcb6d0e0d0cfd6a2c5ac9e28` |
| [Pacote portátil (.zip)](downloads/AutoAgent-3.1.0.zip) | 303 KB | `8df952a2e4ac7cee4c432d8d6014b27244d02719f00d7e98a94045ffbb4a42be` |

O instalador é leve porque as dependências Python são baixadas no primeiro uso, dentro do ambiente virtual. Requisitos: Windows 10/11 de 64 bits e Python 3.11 ou superior com a opção **Add Python to PATH**.

> **Assinatura de código:** o instalador identifica corretamente o fornecedor e o CNPJ nos metadados e no registro do Windows, mas esta build ainda não tem um certificado Authenticode. Por isso o Windows pode mostrar um aviso de segurança com “Fornecedor Desconhecido”. Esse aviso só deixa de aparecer com um certificado de assinatura de código confiável; os metadados de versão não substituem a assinatura.

## Publicação

- **Fornecedor:** Isaque de Medeiros Pinto
- **CNPJ:** 69.410.752/0001-27
- **Site:** https://isaque-medeiros.github.io/Gemini-Integration-Projetc/
- **GitHub:** https://github.com/Isaque-Medeiros
- **Contato:** medeirosisaque765@gmail.com
- **Contato profissional:** isaque.medeiros@ext.totvs.com.br

O instalador grava no Windows os campos `Publisher`, `URLInfoAbout`, `URLUpdateInfo`, `HelpLink`, `Contact`, `Comments` e `DisplayIcon`. O executável também carrega versão, fornecedor, produto, copyright e ícone próprios.

## Estrutura do repositório

```text
.
├── index.html                 página oficial
├── assets/                    identidade visual, fontes, CSS, JS e prévias
├── downloads/                 instalador e pacote portátil publicados
└── source/                    código-fonte do AutoAgent 3.1.0
    ├── autoagent/             núcleo, tarefas e integrações
    ├── installer/             instalador PowerShell, launcher .NET e build
    ├── docs/                  documentação de arquitetura
    └── exemplos/              ordens e configurações de exemplo
```

A documentação técnica completa do AutoAgent está em [`source/README.md`](source/README.md).

## Compilar novamente

Requisitos de build: Windows, PowerShell 5.1, .NET Framework 4.8 (`csc.exe`) e Python 3.11+.

```powershell
python source\installer\build_exe.py
```

O comando gera os artefatos em `source\dist`:

- `AutoAgent-3.1.0\` — pacote extraído;
- `AutoAgent-3.1.0.zip` — pacote portátil;
- `AutoAgent-Setup-3.1.0.exe` — launcher .NET com o pacote embutido.

Depois de compilar, copie os dois arquivos publicados para `downloads/` e atualize os tamanhos e hashes em `index.html` e neste README. Para testar o site localmente:

```powershell
python -m http.server 8080
```

Abra `http://localhost:8080`.

## Assinar o instalador

Para distribuir sem o alerta de “Fornecedor Desconhecido”, obtenha um certificado de assinatura de código (OV/EV) emitido por uma autoridade certificadora confiável, no nome/CNPJ do fornecedor, e assine o `.exe` com timestamp:

```powershell
signtool sign /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 `
  /f certificado.pfx /p "SENHA_DO_CERTIFICADO" `
  downloads\AutoAgent-Setup-3.1.0.exe
```

Certificados atuais também podem exigir token/HSM ou assinatura em nuvem, como o Azure Trusted Signing. Depois de assinar, confira com `Get-AuthenticodeSignature` e publique os novos hashes.

## Licença

AutoAgent é um projeto proprietário de Isaque de Medeiros Pinto. O código-fonte é disponibilizado para auditoria e transparência; não há licença de código aberto associada.
