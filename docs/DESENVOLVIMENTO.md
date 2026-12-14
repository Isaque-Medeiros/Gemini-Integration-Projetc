# Climo — Guia de Desenvolvimento

Este documento é a especificação de referência para manter o **site** e o **executável/instalador** do Climo consistentes. Toda mudança visual ou de build deve passar por aqui antes de ser implementada.

- **Nome comercial:** Climo
- **Descrição:** Auto Agent — agente autônomo para Windows
- **Identificador interno do pacote Python:** `autoagent` (mantido por compatibilidade; o nome comercial é Climo)
- **Versão atual:** 3.3.0

---

## 1. Marca e identidade visual

### 1.1 Nome e assinatura

| Item | Valor |
|---|---|
| Nome | Climo |
| Descritor | Auto Agent |
| Tagline | “Seu PC executa o que você descreve.” |
| Fornecedor | Isaque de Medeiros Pinto |
| CNPJ | 69.410.752/0001-27 |
| GitHub | https://github.com/Isaque-Medeiros |
| Contato | medeirosisaque765@gmail.com |
| Contato profissional | isaque.medeiros@ext.totvs.com.br |

### 1.2 Logo

- Arquivo vetorial: `assets/logo-mark.svg`
- Ícone multi-resolução do instalador: `source/installer/Climo.ico`
- Imagem para o rodapé do instalador: `source/installer/Climo-logo.png`
- Favicon: `assets/favicon.ico` e `assets/favicon.svg`

O símbolo é um **“C” aberto** (um arco com abertura à direita) dentro de um tile azul com canto arredondado e uma faísca no canto superior direito. A faísca reforça o conceito de agente/IA.

### 1.3 Paleta

O tema é claro: fundo branco, superfícies azul-claro e um azul forte para ações.

| Token | Hex | Uso |
|---|---|---|
| `--brand-700` | `#0335C0` | hover/pressionado |
| `--brand-600` | `#0047E0` | links e estados ativos |
| `--brand-500` | `#0A5CFF` | botões primários e acentos |
| `--brand-100` | `#DCE8FF` | bordas e chips claros |
| `--brand-50` | `#EEF4FF` | fundos de seção claros |
| `--sky-100` | `#D9ECFF` | gradientes e realces |
| `--ink` | `#0B1B33` | texto principal |
| `--muted` | `#5A6B85` | texto secundário |
| `--line` | `#E4EAF3` | bordas |
| `--white` | `#FFFFFF` | cartões e fundo |

O gradiente do herói vai de `#0A5CFF` até `#38BDF8` e deságua em `#EAF6FF`. Não usar rosa/lilás: o pedido é **azul bem clarinho e branco**.

### 1.4 Tipografia

Fontes auto-hospedadas em `assets/fonts/` (variáveis, subset latin):

- **Títulos:** Plus Jakarta Sans (500–800) — `plus-jakarta-sans-500800-latin.woff2`
- **Corpo/UI:** Figtree (400–800) — `figtree-400800-latin.woff2`

---

## 2. Estrutura do site

O site é uma única página (`index.html`) com `assets/styles.css` e `assets/app.js`. A inspiração de layout vem de uma landing de agente SaaS em fundo claro, adaptada ao produto de automação de desktop.

Ordem das seções (ids HTML):

1. `#inicio` — Header + Hero
2. `#problema` — Agitação (Sem Climo × Com Climo)
3. `#recursos` — Capacidades / casos de uso (grid de cartões)
4. `#como-funciona` — 4 passos (Descreva → Decide → Executa → Relatório)
5. `#demo` — Demonstração ilustrativa do console
6. `#seguranca` — Execução local e privacidade
7. `#download` — Download (instalador + portátil + SHA-256)
8. `#fornecedor` — Quem está por trás (fornecedor/CNPJ/contato)
9. `#faq` — Perguntas frequentes
10. Footer

### 2.1 Header

- Fixo no topo, fundo branco, borda inferior `--line`.
- Esquerda: logo Climo + versão.
- Centro/direita: links âncora.
- Direita: “GitHub” e CTA primário “Baixar grátis”.
- Mobile: botão hambúrguer e menu em coluna.

### 2.2 Hero

- Seção branca com um **cartão grande arredondado em gradiente azul**.
- Esquerda: H1 branco, subtítulo, CTA primário (Baixar para Windows) e secundário (Ver no GitHub).
- Direita: painel de demonstração do Climo executando uma ordem (mockup de console com etapas animadas).
- Abaixo: faixa de estatísticas reais do produto (11 tipos de tarefa, 28 ações nativas, 4 modelos, 1 clique para instalar).

### 2.3 Conteúdo obrigatório

- Os números exibidos devem ser reais e vir do inventário do pacote (`autoagent/funcoes.py`).
- Os downloads devem apontar para `downloads/Climo-Setup-3.3.0.exe` e `downloads/Climo-3.3.0.zip`.
- O SHA-256 publicado deve ser recalculado a cada build.

---

## 3. Instalador / executável

### 3.1 Arquitetura atual

- `source/installer/build_exe.py` compila um **launcher .NET** com `csc.exe`.
- O pacote Python/scripts é comprimido em `payload.zip` e embutido como recurso.
- Ao executar, o launcher extrai para `%TEMP%`, chama `installer/AutoAgent-Setup.ps1` e limpa a pasta ao sair.
- O instalador gráfico (`AutoAgent-Setup.ps1`) chama `installer/Instalar.ps1`.

### 3.2 Saída de build

| Artefato | Caminho |
|---|---|
| Pacote extraído | `source/dist/Climo-3.3.0/` |
| Portátil | `source/dist/Climo-3.3.0.zip` |
| Instalador | `source/dist/Climo-Setup-3.3.0.exe` |

### 3.3 Interface gráfica do instalador

Requisitos visuais (tema claro):

- Janela branca, tipografia Segoe UI, cantos arredondados.
- Cabeçalho com logo Climo, título, subtítulo e versão.
- Controles com espaçamento generoso e foco azul.
- Botão primário “INSTALAR” azul, botão secundário “Abrir Climo”.
- Barra de progresso e log ao vivo.
- Rodapé com fornecedor, CNPJ, e-mail e GitHub.

### 3.4 Metadados do executável

Preencher via `AssemblyInfo` no build:

- `CompanyName` = Isaque de Medeiros Pinto
- `ProductName` = Climo
- `FileDescription` = Instalador do Climo
- `LegalCopyright` = Copyright (c) 2026 Isaque de Medeiros Pinto - CNPJ 69.410.752/0001-27
- `FileVersion` / `ProductVersion` = 3.3.0.0 / 3.3.0

Registro do Windows (via `Instalar.ps1`):

- `Publisher`, `URLInfoAbout`, `URLUpdateInfo`, `HelpLink`, `Contact`, `Comments`, `DisplayIcon`.

---

## 4. Fluxo de build

```powershell
python source\installer\build_exe.py
```

Pré-requisitos: Windows, PowerShell 5.1, .NET Framework 4.8 (`csc.exe`) e Python 3.11+.

Depois do build:

1. Copiar `Climo-Setup-3.3.0.exe` e `Climo-3.3.0.zip` para `downloads/`.
2. Recalcular SHA-256 e atualizar `index.html` e `README.md`.
3. Atualizar a versão em `source/autoagent/__init__.py` quando necessário.

---

## 5. Desenvolvimento do agente

O funcionamento interno e o modelo de segurança estão em [`AGENTE.md`](AGENTE.md).

- Código do agente: `source/autoagent/` (núcleo) e `source/autoagent/tasks/` (engines).
- Ponto de entrada: `source/cli.py` (CLI), `source/watcher.py` (fila) e `source/inbox_server.py` (HTTP).
- Dependências: `source/requirements.txt`.
- Testes: `cd source` e `python -m pytest` (45 testes; 1 fica pulado sem Git).
- Lint: `ruff check source/autoagent source/tests`.
- Antes de publicar: rodar os testes, atualizar versão em `source/autoagent/__init__.py`, reconstruir o instalador, copiar os artefatos para `downloads/` e recalcular os hashes do site.
- Configurações relevantes: `source/.env.example` (não versionar `source/.env`; use `source/.env` apenas localmente).

Nomes internos (`autoagent`, `AutoAgent.bat`, `AutoAgent/Google` no Cofre) são
mantidos por compatibilidade com instalações existentes.

---

## 6. Assinatura de código

Ver `docs/ASSINATURA.md`.

- O instalador `.exe` pode ser assinado com Authenticode.
- Arquivos `.bat` **não** aceitam assinatura de fornecedor no Windows; o ponto de entrada público deve ser o `.exe`.
- Sem certificado confiável, o Windows continua exibindo “Fornecedor Desconhecido”.
