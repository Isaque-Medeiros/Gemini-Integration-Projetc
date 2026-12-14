# Climo — Registro de Melhorias (v3.2.0)

Documento de acompanhamento das melhorias aplicadas ao produto. Deve ser atualizado a cada versão.

## 1. Identidade e marca

1. **Rebrand para “Climo — Auto Agent”** em todo o produto visível ao usuário.
2. Novo símbolo: “C” aberto com faísca, em gradiente azul, disponível em SVG, PNG e ICO.
3. Paleta nova: fundo branco, superfícies azul-claro (`#EEF4FF` / `#DCE8FF`) e azul forte (`#0A5CFF`).
4. Fontes auto-hospedadas: **Plus Jakarta Sans** (títulos) e **Figtree** (corpo/UI).
5. Nome e metadados do fornecedor mantidos: **Isaque de Medeiros Pinto**, CNPJ `69.410.752/0001-27`, GitHub e e-mails de contato.

## 2. Site

1. Redesign completo da página única no estilo de landing de agente SaaS em tema claro.
2. Hero com cartão em gradiente azul e demonstração animada do console do Climo.
3. Seção de agitação “Sem Climo × Com Climo”.
4. Grid de casos de uso (navegador, controle visual, PowerShell, mídia, contas Google, guardião, código e fila remota).
5. Fluxo “como funciona” em 4 etapas.
6. Seção de segurança e privacidade (execução local, sem telemetria própria, controle de rede).
7. Página de download com instalador, pacote portátil, requisitos e verificação SHA-256.
8. Seção “Fornecedor” com nome, CNPJ, GitHub e contatos.
9. FAQ expandido.
10. Layout responsivo (desktop e celular), acessibilidade básica e animações com suporte a `prefers-reduced-motion`.
11. SEO: título, descrição, Open Graph, JSON-LD, `sitemap.xml`, `robots.txt` e `security.txt`.

## 3. Executável e instalador

1. Instalador renomeado para `Climo-Setup-3.2.0.exe`.
2. Pacote portátil renomeado para `Climo-3.2.0.zip`.
3. Metadados do arquivo preenchidos (Empresa, Produto, Descrição, Copyright, Versão).
4. Novo ícone Climo em todas as resoluções (16 a 256 px).
5. Interface gráfica do instalador redesenhada em tema claro.
6. Registro do Windows preenchido (Publisher, URLInfoAbout, URLUpdateInfo, HelpLink, Contact, Comments e DisplayIcon).
7. Atalhos criados com o nome e o ícone do Climo.

## 4. Documentação e processos

1. `docs/DESENVOLVIMENTO.md` — guia de desenvolvimento do site e do executável.
2. `docs/ASSINATURA.md` — guia de assinatura de código.
3. `README.md` — visão geral, download, build e publicação.
4. Script de assinatura preparado (`tools/sign-installer.ps1`) e certificado de teste local (somente para validação).

## 5. Pendências conhecidas

1. **Assinatura Authenticode de produção** — exige certificado emitido por uma autoridade certificadora (OV/EV) ou Azure Trusted Signing. Sem ela, o Windows exibe “Fornecedor Desconhecido”.
2. A descrição e o campo Website do repositório GitHub dependem de um token com permissão de administração.
