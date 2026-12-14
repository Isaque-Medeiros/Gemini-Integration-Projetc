# Climo — Auto Agent

**Seu PC executa o que você descreve.**

Site oficial e downloads: **https://isaque-medeiros.github.io/Gemini-Integration-Projetc/**

[![Climo — Seu PC executa o que você descreve](assets/og-image.png)](https://isaque-medeiros.github.io/Gemini-Integration-Projetc/)

O **Climo** é um Auto Agent para Windows que transforma ordens em linguagem natural em ações reais: navegador, controle visual de aplicativos, PowerShell, arquivos, captura de tela e relatórios com evidências.

> O nome comercial é **Climo**. Internamente, o pacote Python e alguns scripts mantêm o identificador `autoagent` / `AutoAgent.bat` por compatibilidade.

## Download

| Artefato | Tamanho | SHA-256 |
|---|---|---|
| [Instalador para Windows](downloads/Climo-Setup-3.2.0.exe) | 432 KB | `8dd53e6f4c20a312c5cc9f94797eec6882240204ff47899026d07dc3bebb48d6` |
| [Pacote portátil (.zip)](downloads/Climo-3.2.0.zip) | 292 KB | `0c649a666ae0c98cbd2c224e0ac75af62b97a51e41f8fa54462aa5bf8ff8bd8d` |

O instalador é leve porque as dependências Python são baixadas no primeiro uso, dentro do ambiente virtual. Requisitos: Windows 10/11 de 64 bits e Python 3.11 ou superior com a opção **Add Python to PATH**.

> **Assinatura de código:** o instalador identifica corretamente o fornecedor e o CNPJ nos metadados e no registro do Windows, mas esta build ainda não tem certificado Authenticode. Por isso o Windows pode exibir um aviso de segurança. Consulte [`docs/ASSINATURA.md`](docs/ASSINATURA.md).

## Publicação

- **Fornecedor:** Isaque de Medeiros Pinto
- **CNPJ:** 69.410.752/0001-27
- **Site:** https://isaque-medeiros.github.io/Gemini-Integration-Projetc/
- **GitHub:** https://github.com/Isaque-Medeiros
- **Contato:** medeirosisaque765@gmail.com
- **Contato profissional:** isaque.medeiros@ext.totvs.com.br

O instalador grava no Windows os campos `Publisher`, `URLInfoAbout`, `URLUpdateInfo`, `HelpLink`, `Contact`, `Comments` e `DisplayIcon`.

## Estrutura do repositório

```text
.
├── index.html                 página oficial
├── assets/                    identidade visual, fontes, CSS, JS e prévias
├── downloads/                 instalador e pacote portátil publicados
├── docs/                      documentação de desenvolvimento, melhorias e assinatura
├── tools/                     scripts de geração de marca/prévias e de assinatura
└── source/                    código-fonte do Climo 3.2.0
    ├── autoagent/             núcleo, tarefas e integrações
    ├── installer/             instalador PowerShell, launcher .NET e build
    ├── docs/                  documentação de arquitetura
    └── exemplos/              ordens e configurações de exemplo
```

A documentação técnica completa do Climo está em [`source/README.md`](source/README.md).

## Documentação

- [`docs/DESENVOLVIMENTO.md`](docs/DESENVOLVIMENTO.md) — guia de desenvolvimento do site e do executável.
- [`docs/MELHORIAS.md`](docs/MELHORIAS.md) — registro de todas as melhorias.
- [`docs/ASSINATURA.md`](docs/ASSINATURA.md) — como obter e aplicar a assinatura de código.

## Compilar novamente

Requisitos de build: Windows, PowerShell 5.1, .NET Framework 4.8 (`csc.exe`) e Python 3.11+.

```powershell
python source\installer\build_exe.py
```

O comando gera os artefatos em `source\dist`:

- `Climo-3.2.0\` — pacote extraído;
- `Climo-3.2.0.zip` — pacote portátil;
- `Climo-Setup-3.2.0.exe` — launcher .NET com o pacote embutido.

Depois de compilar, copie os dois arquivos publicados para `downloads/` e atualize os tamanhos e hashes em `index.html` e neste README. Para testar o site localmente:

```powershell
python -m http.server 8080
```

Abra `http://localhost:8080`.

## Assinatura de código

Para distribuir sem o alerta de “Fornecedor Desconhecido”, obtenha um certificado de assinatura de código (OV/EV) ou use Azure Trusted Signing. O guia completo está em [`docs/ASSINATURA.md`](docs/ASSINATURA.md).

## Licença

Climo é um projeto proprietário de Isaque de Medeiros Pinto. O código-fonte é disponibilizado para auditoria e transparência; não há licença de código aberto associada.
